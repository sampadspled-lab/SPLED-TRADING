#!/usr/bin/env python3
"""Build a 120-day historical Binance USD-M 1m universe for SPLED v2.10.

The universe is current active USDT-M perpetuals ranked by current 24h quote
volume. This is a transparent broad-universe replay, not a point-in-time
historical constituents database.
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
import urllib.request
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = "https://data.binance.vision/data/futures/um"
FAPI = "https://fapi.binance.com"
MINUTE_MS = 60_000
EXCLUDED_BASES = {
    "USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "USDE",
    "USDS", "USTC", "EUR", "USD1"
}
LEVERAGED = re.compile(r"(UP|DOWN|BULL|BEAR|[235]L|[235]S)$")


def http_json(url, attempts=6):
    last = None
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "SPLED-v210-FalseBreakoutReplay/1.0"}
            )
            with urllib.request.urlopen(req, timeout=45) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            last = exc
            time.sleep(min(10.0, 1.5 ** attempt))
    raise RuntimeError(f"Binance public API failed: {url}: {last}")


def load_universe(limit):
    exchange = http_json(f"{FAPI}/fapi/v1/exchangeInfo")
    tickers = http_json(f"{FAPI}/fapi/v1/ticker/24hr")
    quote_by_symbol = {
        row.get("symbol"): float(row.get("quoteVolume", 0.0) or 0.0)
        for row in tickers
    }
    candidates = []
    for row in exchange.get("symbols", []):
        symbol = row.get("symbol", "")
        base = row.get("baseAsset", "")
        if (
            row.get("status") != "TRADING"
            or row.get("contractType") != "PERPETUAL"
            or row.get("quoteAsset") != "USDT"
            or not symbol.endswith("USDT")
            or base in EXCLUDED_BASES
            or LEVERAGED.search(base)
        ):
            continue
        quote_volume = quote_by_symbol.get(symbol, 0.0)
        if quote_volume >= 1_000_000:
            candidates.append((symbol, quote_volume))
    candidates.sort(key=lambda x: x[1], reverse=True)

    chosen = [symbol for symbol, _ in candidates[:limit]]
    if "BTCUSDT" not in chosen:
        chosen = (["BTCUSDT"] + chosen)[:limit]
    if len(chosen) < min(limit, 200):
        raise RuntimeError(
            f"Only {len(chosen)} active USDT-M perpetuals passed the universe filters; "
            f"need at least {min(limit, 200)}."
        )
    return chosen, candidates


def download_zip(url, attempts=4):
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


def month_iter(first, last):
    current = date(first.year, first.month, 1)
    while current <= last:
        yield current
        year = current.year + (1 if current.month == 12 else 0)
        month = 1 if current.month == 12 else current.month + 1
        current = date(year, month, 1)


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


def fetch_symbol(symbol, start_ms, end_ms):
    first = datetime.fromtimestamp(start_ms / 1000, timezone.utc).date()
    last = datetime.fromtimestamp(end_ms / 1000, timezone.utc).date()
    all_rows = []
    for month in month_iter(first, last):
        monthly_url = (
            f"{ROOT}/monthly/klines/{symbol}/1m/"
            f"{symbol}-1m-{month.year}-{month.month:02d}.zip"
        )
        payload = download_zip(monthly_url)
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
                daily_payload = download_zip(daily_url)
                if daily_payload:
                    all_rows.extend(parse_kline_zip(daily_payload, start_ms, end_ms))
                day += timedelta(days=1)
    dedup = {row[0]: row for row in all_rows}
    rows = [dedup[key] for key in sorted(dedup)]
    return symbol, rows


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

    # Warm-up for 24h ticker ranking + 250-bar detector, plus 61m exit coverage.
    fetch_start = start_ms - (24 * 60 + 260) * MINUTE_MS
    fetch_end = end_ms + 61 * MINUTE_MS

    chosen, ranked = load_universe(args.symbols)
    print(
        f"Current active USD-M universe: {len(ranked)} eligible contracts; "
        f"downloading top {len(chosen)} by 24h quote turnover",
        flush=True
    )
    results = {}
    errors = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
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
        "source": "Binance public USD-M monthly/daily 1m kline archives",
        "signal_window_start_utc": start.isoformat(),
        "signal_window_end_utc": end.isoformat(),
        "download_start_utc": datetime.fromtimestamp(fetch_start / 1000, timezone.utc).isoformat(),
        "download_end_utc": datetime.fromtimestamp(fetch_end / 1000, timezone.utc).isoformat(),
        "universe_selection": "Current TRADING USDT perpetuals, top by current 24h quote volume",
        "eligible_current_contracts": len(ranked),
        "configured_symbols": chosen,
        "loaded_symbols": [symbol for symbol in chosen if results.get(symbol)],
        "bars_by_symbol": {symbol: len(results.get(symbol, [])) for symbol in chosen},
        "total_bars": total,
        "errors": errors,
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
        "error_count": len(errors)
    }, indent=2), flush=True)

    if total == 0 or "BTCUSDT" not in results or not results["BTCUSDT"]:
        raise RuntimeError("No usable BTCUSDT history; replay cannot run")


if __name__ == "__main__":
    main()
