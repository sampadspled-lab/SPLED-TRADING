#!/usr/bin/env python3
"""Fetch official Binance USD-M daily archive data for the SPLED 2.9.19 replay.

The archive is used instead of fapi REST: GitHub-hosted runners can be geo-restricted
from the live Futures API, while Binance publishes the same historical USD-M klines
as public daily ZIP files at data.binance.vision.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import time
import zipfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ARCHIVE_BASE = "https://data.binance.vision"
S3_LISTING_BASE = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
SYMBOL_PREFIX = "data/futures/um/daily/klines/"
EXCLUDED_BASE = {"USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "USDE", "USDS", "USTC"}
LEVERAGED_SUFFIXES = (
    "UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT",
    "2LUSDT", "2SUSDT", "3LUSDT", "3SUSDT", "5LUSDT", "5SUSDT"
)
# Historical exchangeInfo filters are not part of the kline archive. This very fine
# decimal quantum keeps price rounding numerically stable and is reported as an
# approximation, not represented as the exact Binance tick-size filter.
ARCHIVE_TICK_SIZE_APPROXIMATION = 1e-8
USER_AGENT = "SPLED-2.9.19-Historical-Replay/1.0"


def http_bytes(url: str, *, missing_ok: bool = False) -> bytes | None:
    for attempt in range(6):
        req = Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urlopen(req, timeout=45) as response:
                return response.read()
        except HTTPError as exc:
            if missing_ok and exc.code == 404:
                return None
            if exc.code in (429, 500, 502, 503, 504) and attempt < 5:
                retry_after = exc.headers.get("Retry-After")
                time.sleep(float(retry_after) if retry_after else min(20.0, 2.0 ** attempt))
                continue
            body = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"HTTP {exc.code} for {url}: {body}") from exc
        except (URLError, TimeoutError) as exc:
            if attempt >= 5:
                raise RuntimeError(f"Request failed for {url}: {exc}") from exc
            time.sleep(min(20.0, 1.5 ** attempt))
    raise RuntimeError(f"Request retries exhausted: {url}")


def list_symbol_prefixes() -> list[str]:
    """Enumerate USD-M daily kline symbol folders from Binance's public S3 index."""
    prefixes: set[str] = set()
    token = None
    while True:
        params = {"list-type": "2", "delimiter": "/", "prefix": SYMBOL_PREFIX}
        if token:
            params["continuation-token"] = token
        url = S3_LISTING_BASE + "?" + urlencode(params)
        raw = http_bytes(url)
        if raw is None:
            raise RuntimeError("Binance public S3 listing returned no response")
        root = ET.fromstring(raw)
        for node in root.findall(".//{*}CommonPrefixes/{*}Prefix"):
            if node.text:
                prefixes.add(node.text)
        truncated = root.findtext(".//{*}IsTruncated", default="false").lower() == "true"
        if not truncated:
            break
        token = root.findtext(".//{*}NextContinuationToken")
        if not token:
            raise RuntimeError("S3 listing reports truncation without a continuation token")
    return sorted(prefixes)


def extract_csv_rows(blob: bytes) -> list[list[str]]:
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            bad_member = archive.testzip()
            if bad_member:
                raise RuntimeError(f"Corrupt ZIP member: {bad_member}")
            csv_names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
            if not csv_names:
                raise RuntimeError("ZIP archive does not contain a CSV file")
            with archive.open(csv_names[0]) as raw:
                text = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")
                rows = []
                for row in csv.reader(text):
                    if len(row) < 12:
                        continue
                    try:
                        int(row[0])
                    except (TypeError, ValueError):
                        continue
                    rows.append(row)
                return rows
    except zipfile.BadZipFile as exc:
        raise RuntimeError("Invalid ZIP archive received from Binance public data") from exc


def daily_archive_url(symbol: str, interval: str, day: date) -> str:
    stamp = day.isoformat()
    name = f"{symbol}-{interval}-{stamp}.zip"
    return f"{ARCHIVE_BASE}/{SYMBOL_PREFIX}{symbol}/{interval}/{name}"


def latest_daily_turnover(symbol: str, latest_day: date) -> tuple[str, float] | None:
    url = daily_archive_url(symbol, "1d", latest_day)
    blob = http_bytes(url, missing_ok=True)
    if blob is None:
        return None
    rows = extract_csv_rows(blob)
    if not rows:
        return None
    try:
        turnover = sum(float(row[7]) for row in rows)
    except (IndexError, TypeError, ValueError):
        return None
    if not turnover > 0:
        return None
    return symbol, turnover


def latest_available_daily_archive_day(reference_day: date) -> date:
    """Find the newest published BTCUSDT daily archive, tolerating publication lag."""
    for days_back in range(1, 8):
        candidate = reference_day - timedelta(days=days_back)
        blob = http_bytes(daily_archive_url("BTCUSDT", "1d", candidate), missing_ok=True)
        if blob is None:
            continue
        try:
            rows = extract_csv_rows(blob)
        except Exception:
            continue
        if rows:
            print(
                f"Using latest published complete Binance daily archive: {candidate} "
                f"(lookback={days_back} day(s))",
                flush=True
            )
            return candidate
    raise RuntimeError("No published BTCUSDT daily archive found in the last 7 completed UTC dates")


def eligible_symbol_names(prefixes: list[str]) -> list[str]:
    out = set()
    for prefix in prefixes:
        symbol = prefix.rstrip("/").split("/")[-1].upper()
        if not symbol.endswith("USDT"):
            continue
        base = symbol[:-4]
        if not base or base in EXCLUDED_BASE:
            continue
        if any(symbol.endswith(suffix) for suffix in LEVERAGED_SUFFIXES):
            continue
        out.add(symbol)
    return sorted(out)


def fetch_symbol_history(item: tuple[str, float], dates: list[date], output: str):
    symbol, turnover = item
    combined: dict[str, dict[int, list[str]]] = {"1m": {}, "5m": {}}
    missing = []
    for interval in ("1m", "5m"):
        for day in dates:
            blob = http_bytes(daily_archive_url(symbol, interval, day), missing_ok=True)
            if blob is None:
                missing.append(f"{interval}:{day.isoformat()}")
                continue
            for row in extract_csv_rows(blob):
                try:
                    close_time = int(row[6])
                except (IndexError, ValueError):
                    continue
                combined[interval][close_time] = row

    one_rows = [combined["1m"][t] for t in sorted(combined["1m"])]
    five_rows = [combined["5m"][t] for t in sorted(combined["5m"])]
    if len(one_rows) < 2_000 or len(five_rows) < 300:
        raise RuntimeError(
            f"insufficient archive coverage: 1m={len(one_rows)}, 5m={len(five_rows)}, missing={len(missing)}"
        )

    for interval, rows in (("1m", one_rows), ("5m", five_rows)):
        target = os.path.join(output, f"{symbol}-{interval}.csv")
        with open(target, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["closeTimeMs", "open", "high", "low", "close", "volume", "takerBuyVolume"])
            for row in rows:
                writer.writerow([row[6], row[1], row[2], row[3], row[4], row[5], row[9]])

    return {
        "symbol": symbol,
        "quoteVolumeLastCompleteDayUsdt": turnover,
        "oneMinuteCandles": len(one_rows),
        "fiveMinuteCandles": len(five_rows),
        "missingDailyFiles": missing
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols", type=int, default=150)
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--output", required=True)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    if not 50 <= args.symbols <= 300 or not 3 <= args.days <= 14:
        raise SystemExit("--symbols must be 50..300 and --days must be 3..14")

    os.makedirs(args.output, exist_ok=True)
    today_utc = datetime.now(timezone.utc).date()
    latest_complete_day = latest_available_daily_archive_day(today_utc)
    dates = [latest_complete_day - timedelta(days=i) for i in reversed(range(args.days))]
    start_ms = int(datetime.combine(dates[0], datetime.min.time(), tzinfo=timezone.utc).timestamp() * 1000)
    end_ms = int(datetime.combine(dates[-1] + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).timestamp() * 1000) - 1

    print("Enumerating official Binance USD-M historical archive symbols...", flush=True)
    prefixes = list_symbol_prefixes()
    symbols = eligible_symbol_names(prefixes)
    if len(symbols) < 50:
        raise RuntimeError(f"Only {len(symbols)} USDT symbols found in archive listing")

    print(f"Found {len(symbols)} historical USDT symbol folders. Ranking by last complete 1d archive ({latest_complete_day})...", flush=True)
    turnovers = []
    failures = []
    with ThreadPoolExecutor(max_workers=min(args.workers, 16)) as pool:
        futures = {pool.submit(latest_daily_turnover, symbol, latest_complete_day): symbol for symbol in symbols}
        done = 0
        for future in as_completed(futures):
            done += 1
            symbol = futures[future]
            try:
                result = future.result()
                if result:
                    turnovers.append(result)
            except Exception as exc:
                failures.append({"symbol": symbol, "stage": "daily-volume-ranking", "error": str(exc)})
            if done % 100 == 0 or done == len(futures):
                print(f"Daily turnover files checked: {done}/{len(futures)}; active={len(turnovers)}", flush=True)

    turnovers.sort(key=lambda row: row[1], reverse=True)
    universe = turnovers[:args.symbols]
    if len(universe) < 50:
        raise RuntimeError(f"Only {len(universe)} active USDT symbols had a valid 1d archive")
    if not any(symbol == "BTCUSDT" for symbol, _ in universe) or not any(symbol == "ETHUSDT" for symbol, _ in universe):
        raise RuntimeError("BTCUSDT or ETHUSDT missing from top archive turnover universe")

    universe_file = os.path.join(args.output, "universe.csv")
    with open(universe_file, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["symbol", "quoteVolumeLastCompleteDayUsdt", "tickSizeApproximation"])
        for symbol, turnover in universe:
            writer.writerow([symbol, f"{turnover:.8f}", f"{ARCHIVE_TICK_SIZE_APPROXIMATION:.10g}"])

    print(
        f"Downloading {len(universe)} top-turnover USDT perpetuals, 1m+5m, "
        f"{args.days} complete UTC days ({dates[0]}..{dates[-1]}) from official archive...",
        flush=True
    )
    results = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {
            pool.submit(fetch_symbol_history, item, dates, args.output): item[0]
            for item in universe
        }
        completed = 0
        for future in as_completed(futures):
            completed += 1
            symbol = futures[future]
            try:
                result = future.result()
                results.append(result)
            except Exception as exc:
                failures.append({"symbol": symbol, "stage": "kline-download", "error": str(exc)})
            if completed % 10 == 0 or completed == len(futures):
                print(f"Historical symbol files completed: {completed}/{len(futures)}", flush=True)

    successful = sorted(results, key=lambda row: row["symbol"])
    if len(successful) < 50 or not any(row["symbol"] == "BTCUSDT" for row in successful) or not any(row["symbol"] == "ETHUSDT" for row in successful):
        raise RuntimeError(
            f"Insufficient complete history: successful={len(successful)}; " +
            f"errors={len(failures)}"
        )

    metadata = {
        "source": "Official Binance Public Data Archive: https://data.binance.vision/data/futures/um/daily/klines/",
        "sourceDescription": "Daily ZIP files for USD-M Futures klines; the archive's USD-M kline rows correspond to Binance /fapi/v1/klines.",
        "universeSelection": "Top eligible USDT symbols by quote-asset volume of latest complete UTC 1d archive candle; historical point-in-time universe membership is not reconstructed.",
        "symbolsRequested": len(universe),
        "symbolsDownloaded": len(successful),
        "latestCompleteDailyCandleDateUtc": latest_complete_day.isoformat(),
        "daysRequested": args.days,
        "startTimeMs": start_ms,
        "endTimeMs": end_ms,
        "startUtc": datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc).isoformat(),
        "endUtc": datetime.fromtimestamp(end_ms / 1000, tz=timezone.utc).isoformat(),
        "intervals": ["1m", "5m"],
        "tickSizeNote": "Historical exchangeInfo PRICE_FILTER tick sizes are not part of this kline archive; the replay uses a disclosed 1e-8 decimal quantum solely for numerical price rounding.",
        "symbols": successful,
        "downloadErrors": failures
    }
    with open(os.path.join(args.output, "metadata.json"), "w", encoding="utf-8") as handle:
        json.dump(metadata, handle, indent=2)
    print(
        f"Complete: {len(successful)}/{len(universe)} symbols. "
        f"Metadata: {os.path.join(args.output, 'metadata.json')}",
        flush=True
    )


if __name__ == "__main__":
    main()
