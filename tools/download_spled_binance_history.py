#!/usr/bin/env python3
"""Download real Binance USDⓈ-M Futures OHLCV for SPLED 2.9.19 replay.

The scan universe is selected once by current 24h quote turnover. This is a
bounded historical sample, not a point-in-time survivorship-bias-free universe.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://fapi.binance.com"
EXCLUDED_BASE = {"USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "USDE", "USDS", "USTC"}
LEVERAGED_SUFFIXES = ("UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT",
                      "2LUSDT", "2SUSDT", "3LUSDT", "3SUSDT", "5LUSDT", "5SUSDT")
INTERVAL_MS = {"1m": 60_000, "5m": 300_000}
_request_lock = threading.Lock()
_last_request_at = 0.0
MIN_REQUEST_SPACING_SECONDS = 0.13


def request_json(path: str, params: dict | None = None):
    global _last_request_at
    url = BASE_URL + path
    if params:
        url += "?" + urlencode(params)
    for attempt in range(7):
        with _request_lock:
            delay = MIN_REQUEST_SPACING_SECONDS - (time.monotonic() - _last_request_at)
            if delay > 0:
                time.sleep(delay)
            _last_request_at = time.monotonic()
        req = Request(url, headers={"User-Agent": "SPLED-2.9.19-Historical-Replay/1.0"})
        try:
            with urlopen(req, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code in (418, 429, 500, 502, 503, 504) and attempt < 6:
                retry_after = exc.headers.get("Retry-After")
                wait = float(retry_after) if retry_after else min(30.0, 2.0 ** attempt)
                time.sleep(wait)
                continue
            body = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"Binance HTTP {exc.code}: {body}") from exc
        except (URLError, TimeoutError) as exc:
            if attempt >= 6:
                raise RuntimeError(f"Binance request failed: {exc}") from exc
            time.sleep(min(20.0, 1.5 ** attempt))
    raise RuntimeError(f"Request retries exhausted: {url}")


def eligible_symbols(exchange_info: dict, tickers: list, limit: int):
    ticker_by_symbol = {row.get("symbol"): row for row in tickers if row.get("symbol")}
    eligible = []
    for item in exchange_info.get("symbols", []):
        symbol = str(item.get("symbol", "")).upper()
        base = str(item.get("baseAsset", "")).upper()
        if (item.get("status") != "TRADING" or item.get("contractType") != "PERPETUAL"
                or item.get("quoteAsset") != "USDT" or item.get("marginAsset") != "USDT"
                or base in EXCLUDED_BASE or any(symbol.endswith(x) for x in LEVERAGED_SUFFIXES)):
            continue
        ticker = ticker_by_symbol.get(symbol)
        if not ticker:
            continue
        try:
            quote_volume = float(ticker.get("quoteVolume", 0.0))
        except (TypeError, ValueError):
            continue
        if quote_volume < 1_000_000.0:
            continue
        tick_size = None
        for filt in item.get("filters", []):
            if filt.get("filterType") == "PRICE_FILTER":
                try:
                    tick_size = float(filt.get("tickSize"))
                except (TypeError, ValueError):
                    pass
                break
        if tick_size and tick_size > 0:
            eligible.append((symbol, quote_volume, tick_size))
    eligible.sort(key=lambda row: row[1], reverse=True)
    return eligible[:limit]


def fetch_interval(symbol: str, interval: str, start_ms: int, end_ms: int):
    step = INTERVAL_MS[interval]
    cursor = (start_ms // step) * step
    out = []
    while cursor <= end_ms:
        rows = request_json("/fapi/v1/klines", {
            "symbol": symbol, "interval": interval, "startTime": cursor,
            "endTime": end_ms, "limit": 1500
        })
        if not isinstance(rows, list) or not rows:
            break
        out.extend(row for row in rows if len(row) >= 11 and int(row[6]) <= end_ms)
        last_open = int(rows[-1][0])
        next_cursor = last_open + step
        if next_cursor <= cursor:
            break
        cursor = next_cursor
        if len(rows) < 1500:
            break
    # Deduplicate by close time and keep chronological order.
    unique = {int(row[6]): row for row in out}
    return [unique[k] for k in sorted(unique)]


def write_klines(path: str, rows: list):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["closeTimeMs", "open", "high", "low", "close", "volume", "takerBuyVolume"])
        for row in rows:
            writer.writerow([row[6], row[1], row[2], row[3], row[4], row[5], row[9]])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols", type=int, default=150)
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--output", required=True)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    if not 50 <= args.symbols <= 300 or not 3 <= args.days <= 14:
        raise SystemExit("--symbols must be 50..300 and --days must be 3..14")

    os.makedirs(args.output, exist_ok=True)
    print("Fetching USDⓈ-M exchange metadata and 24h turnover ranking...", flush=True)
    exchange = request_json("/fapi/v1/exchangeInfo")
    tickers = request_json("/fapi/v1/ticker/24hr")
    universe = eligible_symbols(exchange, tickers, args.symbols)
    if len(universe) < 50:
        raise RuntimeError(f"Only {len(universe)} eligible contracts found; expected at least 50")

    end_ms = (int(time.time() * 1000) // 60_000) * 60_000 - 1
    start_ms = end_ms - args.days * 86_400_000
    with open(os.path.join(args.output, "universe.csv"), "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["symbol", "quoteVolume24hUsdt", "tickSize"])
        writer.writerows(universe)

    total = len(universe) * 2
    completed = 0
    errors = []
    def worker(item):
        symbol, _, _ = item
        one = fetch_interval(symbol, "1m", start_ms, end_ms)
        five = fetch_interval(symbol, "5m", start_ms, end_ms)
        write_klines(os.path.join(args.output, f"{symbol}-1m.csv"), one)
        write_klines(os.path.join(args.output, f"{symbol}-5m.csv"), five)
        return symbol, len(one), len(five)

    print(f"Downloading {len(universe)} top-turnover USDT perpetuals, 1m + 5m, "
          f"{args.days} days; workers={args.workers}", flush=True)
    results = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(worker, item): item[0] for item in universe}
        for future in as_completed(futures):
            completed += 2
            symbol = futures[future]
            try:
                results.append(future.result())
                if completed % 20 == 0 or completed == total:
                    print(f"Progress: {completed}/{total} interval files · last={symbol}", flush=True)
            except Exception as exc:
                errors.append((symbol, str(exc)))
                print(f"ERROR {symbol}: {exc}", file=sys.stderr, flush=True)

    # Require a complete common benchmark set and enough symbols for a meaningful replay.
    successful = sorted(results, key=lambda row: row[0])
    if len(successful) < 50 or not any(row[0] == "BTCUSDT" for row in successful) or not any(row[0] == "ETHUSDT" for row in successful):
        raise RuntimeError(f"Insufficient completed market history. successful={len(successful)}, errors={len(errors)}")
    metadata = {
        "source": "Binance USDⓈ-M Futures public /fapi/v1/klines",
        "universeSelection": "Top eligible USDT perpetual contracts by current 24h quoteVolume; point-in-time historical constituents are unavailable",
        "symbolsRequested": len(universe),
        "symbolsDownloaded": len(successful),
        "daysRequested": args.days,
        "startTimeMs": start_ms,
        "endTimeMs": end_ms,
        "startUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start_ms / 1000)),
        "endUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(end_ms / 1000)),
        "intervals": ["1m", "5m"],
        "errors": [{"symbol": s, "error": e} for s, e in errors],
        "candles": [{"symbol": s, "oneMinute": one, "fiveMinute": five} for s, one, five in successful]
    }
    with open(os.path.join(args.output, "metadata.json"), "w", encoding="utf-8") as handle:
        json.dump(metadata, handle, indent=2)
    print(f"Completed: {len(successful)}/{len(universe)} symbols. "
          f"Metadata: {os.path.join(args.output, 'metadata.json')}", flush=True)


if __name__ == "__main__":
    main()
