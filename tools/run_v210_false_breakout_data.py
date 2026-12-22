#!/usr/bin/env python3
"""Build a 120-day Binance USD-M 1m dataset using the public archive's symbol index.

Avoids the live futures exchangeInfo API (blocked from some hosted CI regions).
The universe is discovered from the public USD-M monthly-kline S3 prefixes,
then ranked by the last full test-day's 1m quote volume.
"""
import argparse
import concurrent.futures
import csv
import gzip
import io
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = "https://data.binance.vision/data/futures/um"
S3_LIST = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
MINUTE_MS = 60_000
EXCLUDED_BASES = {
    "USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "USDE",
    "USDS", "USTC", "EUR", "USD1"
}
LEVERAGED = re.compile(r"(UP|DOWN|BULL|BEAR|[235]L|[235]S)$")


def download_bytes(url, attempts=4):
    last_error = None
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "SPLED-v210-FalseBreakoutReplay/1.0"}
            )
            with urllib.request.urlopen(req, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            last_error = exc
        except Exception as exc:
            last_error = exc
        time.sleep(min(8.0, 1.5 ** attempt))
    raise RuntimeError(f"download failed after retries: {url}: {last_error}")


def list_um_archive_symbols():
    """List archived USD-M symbol directories through the public S3 ListObjects API."""
    prefix = "data/futures/um/monthly/klines/"
    marker = None
    symbols = set()
    while True:
        params = {"delimiter": "/", "prefix": prefix}
        if marker:
            params["marker"] = marker
        url = S3_LIST + "?" + urllib.parse.urlencode(params)
        payload = download_bytes(url, attempts=5)
        if not payload:
            raise RuntimeError("Binance public archive symbol index is unavailable")
        root = ET.fromstring(payload)
        for node in root.iter():
            if node.tag.endswith("CommonPrefixes"):
                child = next((x for x in node if x.tag.endswith("Prefix")), None)
                if child is None or not child.text:
                    continue
                symbol = child.text.rstrip("/").split("/")[-1]
                if (
                    symbol.endswith("USDT")
                    and symbol[:-4] not in EXCLUDED_BASES
                    and not LEVERAGED.search(symbol[:-4])
                    and "_" not in symbol
                ):
                    symbols.add(symbol)
        truncated = False
        next_marker = None
        for node in root.iter():
            if node.tag.endswith("IsTruncated"):
                truncated = (node.text or "").lower() == "true"
            elif node.tag.endswith("NextMarker"):
                next_marker = node.text
        if not truncated:
            break
        if not next_marker:
            raise RuntimeError("S3 symbol listing is truncated without a continuation marker")
        marker = next_marker
    if not symbols:
        raise RuntimeError("No USD-M USDT perpetual symbol folders found in archive index")
    return sorted(symbols)


def parse_kline_zip(payload, start_ms, end_ms):
    if not payload:
        return []
    output = []
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = [name for name in archive.namelist() if not name.endswith("/")]
        if not names:
            return []
        with archive.open(names[0]) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8-sig", errors="replace")
            for row in csv.reader(text):
                if len(row) < 11 or not row[0].strip().isdigit():
                    continue
                try:
                    open_ms = int(row[0])
                    close_ms = int(row[6])
                    if open_ms > 10**15:
                        open_ms //= 1000
                    if close_ms > 10**15:
                        close_ms //= 1000
                    if open_ms < start_ms or open_ms > end_ms or close_ms > end_ms:
                        continue
                    output.append((
                        open_ms,
                        float(row[1]), float(row[2]), float(row[3]), float(row[4]),
                        float(row[5]), close_ms, float(row[7]), float(row[10])
                    ))
                except (ValueError, IndexError):
                    continue
    return output


def quote_volume_on_day(symbol, day):
    url = (
        f"{ROOT}/daily/klines/{symbol}/1m/"
        f"{symbol}-1m-{day.isoformat()}.zip"
    )
    payload = download_bytes(url)
    start_ms = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)
    end_ms = start_ms + 24 * 60 * MINUTE_MS - 1
    rows = parse_kline_zip(payload, start_ms, end_ms)
    if not rows:
        return symbol, 0.0
    return symbol, sum(row[7] for row in rows)


def load_universe(limit, rank_day):
    symbols = list_um_archive_symbols()
    print(f"Archive index contains {len(symbols)} USDT-M perpetual symbol folders", flush=True)
    scored = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as pool:
        futures = {pool.submit(quote_volume_on_day, s, rank_day): s for s in symbols}
        for future in concurrent.futures.as_completed(futures):
            symbol = futures[future]
            try:
                item = future.result()
                if item[1] > 0.0:
                    scored.append(item)
            except Exception as exc:
                print(f"Universe rank skipped {symbol}: {exc}", flush=True)
    scored.sort(key=lambda x: x[1], reverse=True)
    chosen = [symbol for symbol, _ in scored[:limit]]
    if "BTCUSDT" not in chosen:
        chosen = (["BTCUSDT"] + chosen)[:limit]
    if len(chosen) < min(limit, 200):
        raise RuntimeError(
            f"Only {len(chosen)} perpetuals have {rank_day} history; need at least {min(limit, 200)}"
        )
    return chosen, scored


def month_iter(first, last):
    current = date(first.year, first.month, 1)
    while current <= last:
        yield current
        year = current.year + (1 if current.month == 12 else 0)
        month = 1 if current.month == 12 else current.month + 1
        current = date(year, month, 1)


def fetch_symbol(symbol, start_ms, end_ms):
    first = datetime.fromtimestamp(start_ms / 1000, timezone.utc).date()
    last = datetime.fromtimestamp(end_ms / 1000, timezone.utc).date()
    all_rows = []
    for month in month_iter(first, last):
        monthly_url = (
            f"{ROOT}/monthly/klines/{symbol}/1m/"
            f"{symbol}-1m-{month.year}-{month.month:02d}.zip"
        )
        payload = download_bytes(monthly_url)
        next_month = date(
            month.year + (1 if month.month == 12 else 0),
            1 if month.month == 12 else month.month + 1,
            1
        )
        month_start = int(datetime(month.year, month.month, 1, tzinfo=timezone.utc).timestamp() * 1000)
        month_end = int(datetime(next_month.year, next_month.month, 1, tzinfo=timezone.utc).timestamp() * 1000) - 1

        if payload:
            all_rows.extend(parse_kline_zip(
                payload, max(start_ms, month_start), min(end_ms, month_end)
            ))
        else:
            day = max(first, month)
            last_day = min(last, next_month - timedelta(days=1))
            while day <= last_day:
                daily_url = (
                    f"{ROOT}/daily/klines/{symbol}/1m/"
                    f"{symbol}-1m-{day.isoformat()}.zip"
                )
                daily_payload = download_bytes(daily_url)
                if daily_payload:
                    all_rows.extend(parse_kline_zip(daily_payload, start_ms, end_ms))
                day += timedelta(days=1)
    dedup = {row[0]: row for row in all_rows}
    return symbol, [dedup[key] for key in sorted(dedup)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start-utc", required=True)
    parser.add_argument("--end-utc", required=True)
    parser.add_argument("--symbols", type=int, default=280)
    parser.add_argument("--output", required=True)
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args()

    start = datetime.fromisoformat(args.start_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
    end = datetime.fromisoformat(args.end_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
    start_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)
    rank_day = end.date()

    # Warm-up for 24h ticker ranking + 250-bar detector, plus 61m exit coverage.
    fetch_start = start_ms - (24 * 60 + 260) * MINUTE_MS
    fetch_end = end_ms + 61 * MINUTE_MS

    chosen, ranked = load_universe(args.symbols, rank_day)
    print(
        f"Ranked on archived 1m quote volume for {rank_day}; "
        f"downloading {len(chosen)} top USD-M USDT perpetuals",
        flush=True
    )
    results = {}
    errors = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
        futures = {
            pool.submit(fetch_symbol, symbol, fetch_start, fetch_end): symbol
            for symbol in chosen
        }
        for future in concurrent.futures.as_completed(futures):
            symbol = futures[future]
            try:
                _, rows = future.result()
                results[symbol] = rows
                print(f"{symbol}: {len(rows):,} bars", flush=True)
            except Exception as exc:
                errors[symbol] = str(exc)
                print(f"{symbol}: ERROR {exc}", flush=True)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with gzip.open(output, "wt", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([
            "symbol", "open_time", "open", "high", "low", "close",
            "base_volume", "close_time", "quote_volume", "taker_buy_quote"
        ])
        for symbol in chosen:
            for row in results.get(symbol, []):
                writer.writerow([symbol, *row])
                total += 1

    manifest = {
        "source": "Binance public USD-M historical monthly/daily 1m kline archives",
        "universe_selection": f"Archive-listed USDT-M perpetuals ranked by {rank_day} historical 1m quote volume",
        "rank_day_utc": rank_day.isoformat(),
        "signal_window_start_utc": start.isoformat(),
        "signal_window_end_utc": end.isoformat(),
        "download_start_utc": datetime.fromtimestamp(fetch_start / 1000, timezone.utc).isoformat(),
        "download_end_utc": datetime.fromtimestamp(fetch_end / 1000, timezone.utc).isoformat(),
        "configured_symbols": chosen,
        "loaded_symbols": [symbol for symbol in chosen if results.get(symbol)],
        "bars_by_symbol": {symbol: len(results.get(symbol, [])) for symbol in chosen},
        "total_bars": total,
        "download_errors": errors,
        "ranked_archive_symbols": [{"symbol": s, "quote_volume_24h": q} for s, q in ranked[:args.symbols]],
        "output_file": str(output),
        "output_size_bytes": output.stat().st_size
    }
    manifest_path = Path(args.manifest)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2))
    print(json.dumps({
        "configured_symbols": len(chosen),
        "loaded_symbols": len(manifest["loaded_symbols"]),
        "total_bars": total,
        "output_size_bytes": manifest["output_size_bytes"],
        "download_error_count": len(errors)
    }, indent=2), flush=True)

    if total == 0 or "BTCUSDT" not in results or not results["BTCUSDT"]:
        raise RuntimeError("No usable BTCUSDT history; replay cannot run")


if __name__ == "__main__":
    main()
