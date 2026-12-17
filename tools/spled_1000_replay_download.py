#!/usr/bin/env python3
"""Download completed Binance USD-M 3m candles for the current SPLED top-liquidity universe."""
import concurrent.futures
import gzip
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://fapi.binance.com"
INTERVAL_MS = 3 * 60 * 1000
DAYS = int(os.environ.get("SPLED_REPLAY_DAYS", "90"))
SYMBOL_LIMIT = int(os.environ.get("SPLED_REPLAY_SYMBOLS", "100"))
WORKERS = 6
OUT = Path(os.environ.get("SPLED_REPLAY_DIR", "build/replay_data"))
EXCLUDED_BASES = {"USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "USDE", "USDS", "USTC"}
LEVERAGED = re.compile(r"(UP|DOWN|BULL|BEAR|[235]L|[235]S)USDT$")
RATE_LOCK = threading.Lock()
LAST_REQUEST = 0.0
MIN_REQUEST_INTERVAL = 0.075


def get_json(path, params=None):
    global LAST_REQUEST
    query = urllib.parse.urlencode(params or {})
    url = BASE + path + (("?" + query) if query else "")
    for attempt in range(7):
        with RATE_LOCK:
            wait = MIN_REQUEST_INTERVAL - (time.monotonic() - LAST_REQUEST)
            if wait > 0:
                time.sleep(wait)
            LAST_REQUEST = time.monotonic()
        request = urllib.request.Request(url, headers={"User-Agent": "SPLED-TRADING-historical-replay/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (418, 429, 500, 502, 503, 504) and attempt < 6:
                retry_after = exc.headers.get("Retry-After")
                delay = float(retry_after) if retry_after and retry_after.isdigit() else min(60, 2 ** attempt)
                time.sleep(delay)
                continue
            body = exc.read().decode("utf-8", errors="replace")[:250]
            raise RuntimeError(f"Binance HTTP {exc.code} for {path}: {body}") from exc
        except Exception:
            if attempt >= 6:
                raise
            time.sleep(min(30, 2 ** attempt))
    raise RuntimeError("Binance retry budget exhausted")


def ranked_universe():
    info = get_json("/fapi/v1/exchangeInfo")
    tickers = get_json("/fapi/v1/ticker/24hr")
    ticker_by_symbol = {x.get("symbol"): x for x in tickers}
    allowed = set()
    for row in info.get("symbols", []):
        symbol = str(row.get("symbol", "")).upper()
        base = str(row.get("baseAsset", "")).upper()
        if (symbol and row.get("status") == "TRADING" and row.get("contractType") == "PERPETUAL"
                and row.get("quoteAsset") == "USDT" and row.get("marginAsset") == "USDT"
                and base not in EXCLUDED_BASES and not LEVERAGED.search(symbol)):
            allowed.add(symbol)

    ranked = []
    for symbol in allowed:
        t = ticker_by_symbol.get(symbol)
        if not t:
            continue
        try:
            last = float(t["lastPrice"])
            high = float(t["highPrice"])
            low = float(t["lowPrice"])
            quote_volume = float(t["quoteVolume"])
            daily_move = min(60.0, max(0.0, abs(float(t["priceChangePercent"]))))
            daily_range = min(60.0, max(0.0, (high - low) / last * 100.0)) if last > 0 else 0.0
            if not all(math.isfinite(x) for x in (last, high, low, quote_volume)) or quote_volume < 1_000_000:
                continue
            rank_score = daily_move * 0.45 + daily_range * 0.35 + math.log1p(max(0.0, quote_volume)) * 0.20
            ranked.append((rank_score, symbol, quote_volume))
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
    ranked.sort(reverse=True)
    chosen = [x[1] for x in ranked[:SYMBOL_LIMIT]]
    if "BTCUSDT" in allowed and "BTCUSDT" not in chosen:
        chosen.append("BTCUSDT")
    return ranked, chosen


def download_symbol(symbol, start_ms, end_ms):
    path = OUT / (symbol + ".csv.gz")
    count = 0
    cursor = start_ms
    with gzip.open(path, "wt", encoding="utf-8", newline="", compresslevel=3) as handle:
        handle.write("open_time,open,high,low,close,volume,taker_buy_volume\n")
        while cursor < end_ms:
            rows = get_json("/fapi/v1/klines", {
                "symbol": symbol, "interval": "3m", "startTime": cursor,
                "endTime": end_ms - 1, "limit": 1500
            })
            if not rows:
                break
            last_open = None
            for row in rows:
                try:
                    open_time = int(row[0])
                    close_time = int(row[6])
                    if close_time >= end_ms:
                        continue
                    values = [float(row[i]) for i in (1, 2, 3, 4, 5, 9)]
                    if not all(math.isfinite(v) for v in values):
                        continue
                    if values[0] <= 0 or values[2] <= 0 or values[4] <= 0 or values[5] < 0:
                        continue
                    handle.write(",".join([str(open_time)] + [format(v, ".12g") for v in values]) + "\n")
                    count += 1
                    last_open = open_time
                except (ValueError, TypeError, IndexError):
                    continue
            if last_open is None:
                break
            next_cursor = last_open + INTERVAL_MS
            if next_cursor <= cursor:
                raise RuntimeError(f"Pagination did not advance for {symbol}")
            cursor = next_cursor
    return {"symbol": symbol, "rows": count, "file": str(path)}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    ranked, symbols = ranked_universe()
    now_ms = int(time.time() * 1000)
    end_ms = (now_ms // INTERVAL_MS) * INTERVAL_MS
    start_ms = ((end_ms - DAYS * 24 * 60 * 60 * 1000) // INTERVAL_MS) * INTERVAL_MS
    print(f"Eligible current USDT perpetuals: {len(ranked)}; downloading {len(symbols)} symbols for {DAYS} days.", flush=True)

    results = []
    failures = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(download_symbol, symbol, start_ms, end_ms): symbol for symbol in symbols}
        for future in concurrent.futures.as_completed(futures):
            symbol = futures[future]
            try:
                item = future.result()
                results.append(item)
                print(f"{symbol}: {item['rows']} completed 3m candles", flush=True)
            except Exception as exc:
                failures.append({"symbol": symbol, "error": str(exc)})
                print(f"FAILED {symbol}: {exc}", flush=True)

    results.sort(key=lambda x: x["symbol"])
    total_rows = sum(x["rows"] for x in results)
    manifest = {
        "source": "Binance USD-M Futures public /fapi/v1/klines",
        "interval": "3m",
        "requested_days": DAYS,
        "start_time_utc_ms": start_ms,
        "end_time_utc_ms_exclusive": end_ms,
        "selection": "Current eligible USDT perpetual universe; app-equivalent 24h rank score; top N plus BTCUSDT",
        "requested_symbol_limit": SYMBOL_LIMIT,
        "symbols_downloaded": len(results),
        "total_completed_candles": total_rows,
        "assumed_historical_spread_pct_for_replay": 0.02,
        "failed_symbols": failures,
        "files": results,
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps({k: manifest[k] for k in ("requested_days", "symbols_downloaded", "total_completed_candles", "failed_symbols")}, indent=2), flush=True)
    if len(results) < max(25, SYMBOL_LIMIT // 2) or total_rows < 100_000:
        raise SystemExit("Insufficient historical data downloaded for a meaningful replay")


if __name__ == "__main__":
    main()
