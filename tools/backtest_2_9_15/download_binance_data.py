#!/usr/bin/env python3
"""Download reproducible Binance USD-M 3m trade/mark/funding data for SPLED 2.9.15 replay."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

BASE = "https://fapi.binance.com"
INTERVAL_MS = 180_000
LIMIT = 1_500
MIN_REQUEST_GAP_SECONDS = 0.38  # conservative aggregate pacing for weighted kline endpoints


class GlobalPacer:
    def __init__(self, gap: float) -> None:
        self.gap = gap
        self.lock = threading.Lock()
        self.next_at = 0.0

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            delay = max(0.0, self.next_at - now)
            self.next_at = max(now, self.next_at) + self.gap
        if delay:
            time.sleep(delay)


PACER = GlobalPacer(MIN_REQUEST_GAP_SECONDS)
LOCAL = threading.local()


def session() -> requests.Session:
    if not hasattr(LOCAL, "session"):
        s = requests.Session()
        s.headers.update({"User-Agent": "SPLED-2.9.15-historical-audit/1.0"})
        LOCAL.session = s
    return LOCAL.session


def api_get(path: str, params: dict[str, Any] | None = None) -> Any:
    url = BASE + path
    for attempt in range(9):
        PACER.wait()
        try:
            response = session().get(url, params=params, timeout=(10, 45))
            if response.status_code in (418, 429):
                retry_after = float(response.headers.get("Retry-After", "2"))
                time.sleep(max(retry_after, 2.0) * (attempt + 1))
                continue
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError):
            if attempt == 8:
                raise
            time.sleep(min(2 ** attempt, 20))
    raise RuntimeError(f"Request retries exhausted: {url}")


def fmt_utc(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def fetch_klines(path: str, symbol: str, start_ms: int, end_open_ms: int) -> dict[int, list[Any]]:
    rows: dict[int, list[Any]] = {}
    cursor = start_ms
    while cursor <= end_open_ms:
        page = api_get(path, {
            "symbol": symbol,
            "interval": "3m",
            "startTime": cursor,
            "endTime": end_open_ms + INTERVAL_MS - 1,
            "limit": LIMIT,
        })
        if not page:
            break
        for row in page:
            open_ms = int(row[0])
            if start_ms <= open_ms <= end_open_ms:
                rows[open_ms] = row
        last_open = int(page[-1][0])
        next_cursor = last_open + INTERVAL_MS
        if next_cursor <= cursor or next_cursor > end_open_ms:
            break
        cursor = next_cursor
    return rows


def fetch_funding(symbol: str, start_ms: int, end_ms: int) -> list[dict[str, Any]]:
    data = api_get("/fapi/v1/fundingRate", {
        "symbol": symbol,
        "startTime": start_ms,
        "endTime": end_ms,
        "limit": 1000,
    })
    return [
        {
            "symbol": symbol,
            "fundingTime": int(x["fundingTime"]),
            "fundingRate": float(x["fundingRate"]),
            "markPrice": float(x.get("markPrice", 0.0) or 0.0),
        }
        for x in data
        if start_ms <= int(x["fundingTime"]) <= end_ms
    ]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols", type=int, default=60)
    parser.add_argument("--lookback-days", type=int, default=45)
    parser.add_argument("--out-dir", default="app/src/test/resources")
    args = parser.parse_args()

    now_ms = int(time.time() * 1000)
    end_open_ms = ((now_ms // INTERVAL_MS) * INTERVAL_MS) - INTERVAL_MS
    start_ms = (((now_ms - args.lookback_days * 86_400_000) // INTERVAL_MS) * INTERVAL_MS)
    expected_times = list(range(start_ms, end_open_ms + 1, INTERVAL_MS))
    if len(expected_times) < args.lookback_days * 24 * 20 * 0.98:
        raise RuntimeError("Historical window unexpectedly short")

    exchange_info, tickers, book_rows = (
        api_get("/fapi/v1/exchangeInfo"),
        api_get("/fapi/v1/ticker/24hr"),
        api_get("/fapi/v1/ticker/bookTicker"),
    )
    eligible = {
        x["symbol"] for x in exchange_info["symbols"]
        if x.get("status") == "TRADING"
        and x.get("contractType") == "PERPETUAL"
        and x.get("quoteAsset") == "USDT"
        and x.get("marginAsset") == "USDT"
        and x.get("symbol", "").endswith("USDT")
    }
    tick_by_symbol = {x["symbol"]: x for x in tickers if x.get("symbol") in eligible}
    book_by_symbol = {x["symbol"]: x for x in book_rows if x.get("symbol") in eligible}

    ranked: list[tuple[float, str, float]] = []
    for symbol, ticker in tick_by_symbol.items():
        last = float(ticker.get("lastPrice", 0.0))
        quote_volume = float(ticker.get("quoteVolume", 0.0))
        if last <= 0 or quote_volume < 1_000_000:
            continue
        book = book_by_symbol.get(symbol)
        if not book:
            continue
        bid, ask = float(book.get("bidPrice", 0)), float(book.get("askPrice", 0))
        if bid <= 0 or ask < bid:
            continue
        spread_pct = (ask - bid) / ((ask + bid) / 2) * 100
        if not math.isfinite(spread_pct) or spread_pct > 0.12:
            continue
        daily_move = min(abs(float(ticker.get("priceChangePercent", 0))), 60.0)
        daily_range = min(max(float(ticker.get("highPrice", 0)) - float(ticker.get("lowPrice", 0),) , 0.0) / last * 100, 60.0)
        turnover = math.log1p(max(quote_volume, 0.0))
        rank_score = daily_move * 0.45 + daily_range * 0.35 + turnover * 0.20
        ranked.append((rank_score, symbol, spread_pct))
    ranked.sort(reverse=True)
    if len(ranked) < args.symbols:
        raise RuntimeError(f"Only {len(ranked)} eligible liquid contracts; need {args.symbols}")

    selected: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []

    def fetch_one(item: tuple[float, str, float]) -> dict[str, Any]:
        rank_score, symbol, spread = item
        trade = fetch_klines("/fapi/v1/klines", symbol, start_ms, end_open_ms)
        mark = fetch_klines("/fapi/v1/markPriceKlines", symbol, start_ms, end_open_ms)
        funding = fetch_funding(symbol, start_ms, end_open_ms)
        common = sorted(set(trade).intersection(mark).intersection(expected_times))
        coverage = len(common) / max(len(expected_times), 1)
        if coverage < 0.985:
            raise ValueError(f"{symbol}: only {coverage:.2%} aligned trade/mark coverage")
        return {
            "rank_score": rank_score,
            "symbol": symbol,
            "spreadPct": spread,
            "trade": trade,
            "mark": mark,
            "times": common,
            "funding": funding,
            "coverage": coverage,
        }

    # Fetch candidates in ranked order, allowing newer listings with short history to be skipped.
    # A bounded thread pool is used; the global pacer still controls aggregate request rate.
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {pool.submit(fetch_one, item): item for item in ranked[: min(len(ranked), args.symbols + 35)]}
        for future in as_completed(futures):
            item = futures[future]
            try:
                selected.append(future.result())
            except Exception as exc:
                failures.append({"symbol": item[1], "reason": str(exc)[:240]})
            if len(selected) >= args.symbols:
                # Remaining in-flight requests are allowed to complete, but only the top
                # ranked successful contracts are kept in the final audit set.
                pass

    selected.sort(key=lambda x: x["rank_score"], reverse=True)
    selected = selected[:args.symbols]
    if len(selected) < 30:
        raise RuntimeError(f"Only {len(selected)} symbols had aligned full history")

    # Use a common time axis so the Kotlin replay can model the scanner's simultaneous market scan.
    common_times = set(selected[0]["times"])
    for item in selected[1:]:
        common_times.intersection_update(item["times"])
    common_list = sorted(common_times)
    common_coverage = len(common_list) / max(len(expected_times), 1)
    while common_coverage < 0.90 and len(selected) > 30:
        # Drop the weakest coverage/rank symbol and recompute the common time axis.
        drop = min(selected, key=lambda x: (x["coverage"], x["rank_score"]))
        selected.remove(drop)
        common_times = set(selected[0]["times"])
        for item in selected[1:]:
            common_times.intersection_update(item["times"])
        common_list = sorted(common_times)
        common_coverage = len(common_list) / max(len(expected_times), 1)
    if common_coverage < 0.90:
        raise RuntimeError(f"Aligned common time coverage too low: {common_coverage:.2%}")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    market_path = out_dir / "spled_2_9_15_market.csv.gz"
    funding_path = out_dir / "spled_2_9_15_funding.csv.gz"

    with gzip.open(market_path, "wt", newline="", encoding="utf-8") as gz:
        writer = csv.writer(gz)
        writer.writerow([
            "symbol", "openTime", "open", "high", "low", "close", "volume", "takerBuyVolume",
            "markOpen", "markHigh", "markLow", "markClose", "spreadPct",
        ])
        for item in selected:
            symbol = item["symbol"]
            spread = item["spreadPct"]
            for t in common_list:
                a, m = item["trade"][t], item["mark"][t]
                taker_buy = float(a[9]) if len(a) > 9 else 0.0
                writer.writerow([
                    symbol, t, a[1], a[2], a[3], a[4], a[5], taker_buy,
                    m[1], m[2], m[3], m[4], f"{spread:.8f}",
                ])

    funding_count = 0
    with gzip.open(funding_path, "wt", newline="", encoding="utf-8") as gz:
        writer = csv.writer(gz)
        writer.writerow(["symbol", "fundingTime", "fundingRate", "markPrice"])
        for item in selected:
            for f in item["funding"]:
                if common_list[0] <= f["fundingTime"] <= common_list[-1] + INTERVAL_MS:
                    writer.writerow([item["symbol"], f["fundingTime"], f["fundingRate"], f["markPrice"]])
                    funding_count += 1

    metadata = {
        "strategy_version": "2.9.15",
        "source_commit": "ff5032c5a13015e9c031c9ce95acd48d5fb4a8b6",
        "data_source": "Binance USD-M Futures public REST API",
        "interval": "3m",
        "start_utc": fmt_utc(common_list[0]),
        "end_utc": fmt_utc(common_list[-1] + INTERVAL_MS - 1),
        "requested_lookback_days": args.lookback_days,
        "requested_symbols": args.symbols,
        "symbols_used": [
            {"symbol": x["symbol"], "current_spread_pct_assumption": x["spreadPct"],
             "universe_rank_score_at_download": x["rank_score"], "individual_data_coverage": x["coverage"]}
            for x in selected
        ],
        "common_bar_count_per_symbol": len(common_list),
        "common_time_coverage": common_coverage,
        "market_rows": len(selected) * len(common_list),
        "funding_events": funding_count,
        "selection_note": "Universe is ranked using the app's 24h movement/range/turnover formula at download time; this introduces current-universe survivorship bias.",
        "spread_note": "Current top-of-book spread is held constant per symbol over the historical window because historical order-book snapshots are not included.",
        "exit_data_note": "Historical mark-price OHLC is used for position management, matching the app's mark-price paper valuation more closely than last-trade candles.",
        "funding_note": "Historical funding rates and reported funding mark prices are included and replayed at settlement timestamps.",
        "failed_candidates": failures[:50],
    }
    (out_dir / "spled_2_9_15_dataset_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    print(json.dumps({
        "market_file": str(market_path),
        "funding_file": str(funding_path),
        "symbols": len(selected),
        "bars_per_symbol": len(common_list),
        "market_rows": len(selected) * len(common_list),
        "funding_events": funding_count,
        "common_time_coverage": common_coverage,
        "start_utc": metadata["start_utc"],
        "end_utc": metadata["end_utc"],
    }, indent=2))


if __name__ == "__main__":
    main()
