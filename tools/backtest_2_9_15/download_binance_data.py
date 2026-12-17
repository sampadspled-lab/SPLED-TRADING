#!/usr/bin/env python3
"""Download Binance Vision USD-M 3m trade/mark/funding archives for SPLED 2.9.15 replay."""
from __future__ import annotations

import argparse
import bisect
import csv
import gzip
import io
import json
import math
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

BASE = "https://data.binance.vision/data/futures/um"
INTERVAL_MS = 180_000
ONE_MINUTE_MS = 60_000
SPREAD_PROXY_PCT = 0.05  # no historical bid/ask snapshots in the public archives
CANDIDATE_SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT",
    "ADAUSDT", "LINKUSDT", "AVAXUSDT", "LTCUSDT", "BCHUSDT", "DOTUSDT",
    "TRXUSDT", "ETCUSDT", "NEARUSDT", "APTUSDT", "ARBUSDT", "OPUSDT",
    "SUIUSDT", "TONUSDT", "INJUSDT", "UNIUSDT", "AAVEUSDT", "FILUSDT",
    "ATOMUSDT", "ICPUSDT", "XLMUSDT", "HBARUSDT", "VETUSDT", "ALGOUSDT",
    "FETUSDT", "RENDERUSDT", "TAOUSDT", "WLDUSDT", "SEIUSDT", "TIAUSDT",
    "JUPUSDT", "ONDOUSDT", "PENDLEUSDT", "CRVUSDT", "MKRUSDT", "SNXUSDT",
    "DYDXUSDT", "ZROUSDT", "STXUSDT", "ORDIUSDT", "GALAUSDT", "SANDUSDT",
    "MANAUSDT", "COMPUSDT", "EGLDUSDT", "RUNEUSDT", "LDOUSDT", "ENSUSDT",
    "TRBUSDT", "WIFUSDT", "PEPEUSDT", "SHIBUSDT", "1000PEPEUSDT",
    "1000SHIBUSDT", "1000BONKUSDT", "1000FLOKIUSDT", "1000SATSUSDT",
    "1000RATSUSDT", "1000XECUSDT", "1000LUNCUSDT", "1000CATIUSDT",
    "1000CHEEMSUSDT", "BOMEUSDT", "MEWUSDT", "TURBOUSDT", "NOTUSDT",
    "IOUSDT", "ENAUSDT", "ETHFIUSDT", "EIGENUSDT", "STRKUSDT",
    "PYTHUSDT", "JTOUSDT", "GMTUSDT", "APEUSDT", "AXSUSDT", "CHZUSDT",
    "ZKUSDT", "BLURUSDT", "MASKUSDT", "CFXUSDT", "KASUSDT", "MINAUSDT",
    "QNTUSDT", "XMRUSDT", "ZECUSDT", "DASHUSDT", "XTZUSDT", "IOTAUSDT",
    "KAVAUSDT", "ARUSDT", "STORJUSDT", "LPTUSDT", "BANDUSDT", "ANKRUSDT",
    "HOTUSDT", "RSRUSDT", "COTIUSDT", "ONEUSDT", "ZILUSDT", "SKLUSDT",
    "OCEANUSDT", "ACHUSDT", "API3USDT", "YFIUSDT", "SUSHIUSDT", "BALUSDT",
    "1INCHUSDT", "LRCUSDT", "ENJUSDT", "IMXUSDT", "GRTUSDT", "ROSEUSDT",
    "CELOUSDT", "FLOWUSDT", "THETAUSDT", "NEOUSDT", "ONTUSDT", "WAVESUSDT",
    "QTUMUSDT", "IOSTUSDT", "ICXUSDT", "RVNUSDT", "DENTUSDT", "CELRUSDT",
]


def http_get(url: str) -> bytes | None:
    # Binance Vision is a static public archive host and avoids the REST API's 451 restriction.
    for attempt in range(7):
        try:
            response = requests.get(
                url, timeout=(15, 60),
                headers={"User-Agent": "SPLED-2.9.15-historical-audit/1.0"}
            )
            if response.status_code == 404:
                return None
            if response.status_code in (429, 500, 502, 503, 504):
                time.sleep(min(2 ** attempt, 20))
                continue
            response.raise_for_status()
            return response.content
        except requests.RequestException:
            if attempt == 6:
                raise
            time.sleep(min(2 ** attempt, 20))
    return None


def zip_rows(url: str) -> list[list[str]] | None:
    payload = http_get(url)
    if payload is None:
        return None
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = [n for n in archive.namelist() if n.lower().endswith(".csv")]
        if not names:
            raise ValueError(f"No CSV member in {url}")
        with archive.open(names[0]) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8")
            return list(csv.reader(text))


def month_starts(start: date, end: date) -> list[date]:
    cur = date(start.year, start.month, 1)
    result = []
    while cur <= end:
        result.append(cur)
        cur = date(cur.year + (cur.month == 12), 1 if cur.month == 12 else cur.month + 1, 1)
    return result


def parse_kline_rows(rows: list[list[str]] | None, start_ms: int, end_ms: int) -> dict[int, list[str]]:
    result: dict[int, list[str]] = {}
    if not rows:
        return result
    for row in rows:
        if len(row) < 11:
            continue
        try:
            t = int(float(row[0]))
        except (ValueError, TypeError):
            continue  # defensive header handling
        if start_ms <= t <= end_ms:
            result[t] = row
    return result


def fetch_kline_archive(dataset: str, symbol: str, start_ms: int, end_ms: int, interval: str = "3m") -> dict[int, list[str]]:
    start_date = datetime.fromtimestamp(start_ms / 1000, timezone.utc).date()
    end_date = datetime.fromtimestamp(end_ms / 1000, timezone.utc).date()
    result: dict[int, list[str]] = {}
    for month in month_starts(start_date, end_date):
        month_end = date(month.year + (month.month == 12), 1 if month.month == 12 else month.month + 1, 1) - timedelta(days=1)
        monthly_name = f"{symbol}-{interval}-{month:%Y-%m}.zip"
        monthly_url = f"{BASE}/monthly/{dataset}/{symbol}/{interval}/{monthly_name}"
        monthly_rows = zip_rows(monthly_url)
        if monthly_rows is not None:
            result.update(parse_kline_rows(monthly_rows, start_ms, end_ms))
            continue

        # Current/partially published month: use daily files (daily archives are published next day).
        day = max(month, start_date)
        last_day = min(month_end, end_date)
        while day <= last_day:
            daily_name = f"{symbol}-{interval}-{day:%Y-%m-%d}.zip"
            daily_url = f"{BASE}/daily/{dataset}/{symbol}/{interval}/{daily_name}"
            result.update(parse_kline_rows(zip_rows(daily_url), start_ms, end_ms))
            day += timedelta(days=1)
    return result


def fetch_funding_archive(symbol: str, start_ms: int, end_ms: int) -> tuple[list[dict[str, Any]], list[str]]:
    start_date = datetime.fromtimestamp(start_ms / 1000, timezone.utc).date()
    end_date = datetime.fromtimestamp(end_ms / 1000, timezone.utc).date()
    rows_out: dict[int, dict[str, Any]] = {}
    missing_months: list[str] = []
    for month in month_starts(start_date, end_date):
        filename = f"{symbol}-fundingRate-{month:%Y-%m}.zip"
        url = f"{BASE}/monthly/fundingRate/{symbol}/{filename}"
        rows = zip_rows(url)
        if rows is None:
            missing_months.append(month.strftime("%Y-%m"))
            continue
        for row in rows:
            if len(row) < 3 or row[0].lower() == "calc_time":
                continue
            try:
                t, hours, rate = int(float(row[0])), float(row[1]), float(row[2])
            except (ValueError, TypeError):
                continue
            if start_ms <= t <= end_ms:
                rows_out[t] = {
                    "symbol": symbol,
                    "fundingTime": t,
                    "fundingIntervalHours": hours,
                    "fundingRate": rate,
                }
    return [rows_out[t] for t in sorted(rows_out)], missing_months


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols", type=int, default=60)
    parser.add_argument("--lookback-days", type=int, default=45)
    parser.add_argument("--out-dir", default="app/src/test/resources")
    args = parser.parse_args()

    now = datetime.now(timezone.utc)
    end_ms = (int(now.timestamp() * 1000) // INTERVAL_MS) * INTERVAL_MS - INTERVAL_MS
    start_ms = (int((now - timedelta(days=args.lookback_days)).timestamp() * 1000) // INTERVAL_MS) * INTERVAL_MS
    expected_times = list(range(start_ms, end_ms + 1, INTERVAL_MS))
    if len(expected_times) < args.lookback_days * 24 * 20 * 0.98:
        raise RuntimeError("Historical window unexpectedly short")

    # The REST exchange-info/ticker endpoints return HTTP 451 from this CI region.
    # Use a fixed broad USD-M symbol candidate set and retain only pairs with full archives.
    candidates = list(dict.fromkeys(CANDIDATE_SYMBOLS))
    selected: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []

    def fetch_one(symbol: str) -> dict[str, Any]:
        trade = fetch_kline_archive("klines", symbol, start_ms, end_ms)
        mark = fetch_kline_archive("markPriceKlines", symbol, start_ms, end_ms)
        common = sorted(set(trade).intersection(mark).intersection(expected_times))
        coverage = len(common) / max(len(expected_times), 1)
        if coverage < 0.985:
            raise ValueError(f"{symbol}: aligned trade/mark coverage only {coverage:.2%}")
        funds, missing_funding_months = fetch_funding_archive(symbol, start_ms, end_ms)
        # 24h turnover/movement ranking cannot be fetched from the restricted REST API.
        # Rank the surviving universe by mean historical dollar volume and daily range
        # measured at the end of the backtest window. This selection bias is documented.
        last_day = [t for t in common if t >= end_ms - 86_400_000]
        quote_vol = 0.0
        daily_move = 0.0
        daily_range = 0.0
        if last_day:
            for t in last_day:
                quote_vol += float(trade[t][7])
            first = trade[last_day[0]]
            last = trade[last_day[-1]]
            ref_open = max(float(first[1]), 1e-12)
            ref_close = max(float(last[4]), 1e-12)
            day_high = max(float(trade[t][2]) for t in last_day)
            day_low = min(float(trade[t][3]) for t in last_day)
            daily_move = min(abs(ref_close / ref_open - 1.0) * 100.0, 60.0)
            daily_range = min((day_high - day_low) / ref_close * 100.0, 60.0)
        turnover = math.log1p(max(quote_vol, 0.0))
        rank = daily_move * 0.45 + daily_range * 0.35 + turnover * 0.20
        return {
            "symbol": symbol,
            "trade": trade,
            "mark": mark,
            "times": common,
            "funding": funds,
            "coverage": coverage,
            "ranking_score": rank,
            "missing_funding_months": missing_funding_months,
        }

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(fetch_one, symbol): symbol for symbol in candidates}
        for future in as_completed(futures):
            symbol = futures[future]
            try:
                selected.append(future.result())
            except Exception as exc:
                failures.append({"symbol": symbol, "reason": str(exc)[:240]})

    selected.sort(key=lambda x: x["ranking_score"], reverse=True)
    selected = selected[:args.symbols]
    if len(selected) < 30:
        raise RuntimeError(f"Only {len(selected)} symbols had complete Binance Vision history; need >=30")

    # Restrict to a common 3m time axis to ensure simultaneous scanner decisions.
    common_times = set(selected[0]["times"])
    for item in selected[1:]:
        common_times.intersection_update(item["times"])
    common_list = sorted(common_times)
    common_coverage = len(common_list) / max(len(expected_times), 1)
    while common_coverage < 0.90 and len(selected) > 30:
        selected.remove(min(selected, key=lambda x: (x["coverage"], x["ranking_score"])))
        common_times = set(selected[0]["times"])
        for item in selected[1:]:
            common_times.intersection_update(item["times"])
        common_list = sorted(common_times)
        common_coverage = len(common_list) / max(len(expected_times), 1)
    if common_coverage < 0.90:
        raise RuntimeError(f"Aligned common coverage only {common_coverage:.2%}")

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
            for t in common_list:
                a, m = item["trade"][t], item["mark"][t]
                taker_buy = float(a[9]) if len(a) > 9 else 0.0
                writer.writerow([
                    symbol, t, a[1], a[2], a[3], a[4], a[5], taker_buy,
                    m[1], m[2], m[3], m[4], f"{SPREAD_PROXY_PCT:.8f}",
                ])

    # A separate 1m trade-kline archive supports the live engine's independent
    # short-horizon continuation check. The last 1m close is aligned to the final
    # completed 3m candle; no forming 1m bar is used by the replay.
    one_minute_end_ms = end_ms + INTERVAL_MS - ONE_MINUTE_MS
    expected_one_minute_rows = (one_minute_end_ms - start_ms) // ONE_MINUTE_MS + 1
    one_minute_path = out_dir / "spled_2_9_16_one_minute.csv.gz"

    def fetch_one_minute(symbol: str) -> tuple[str, dict[int, list[str]]]:
        minute_rows = fetch_kline_archive("klines", symbol, start_ms, one_minute_end_ms, "1m")
        coverage = len(minute_rows) / max(expected_one_minute_rows, 1)
        if coverage < 0.98:
            raise ValueError(f"{symbol}: 1m archive coverage only {coverage:.2%}")
        return symbol, minute_rows

    one_minute_coverage: dict[str, float] = {}
    one_minute_count = 0
    with gzip.open(one_minute_path, "wt", newline="", encoding="utf-8") as gz:
        writer = csv.writer(gz)
        writer.writerow(["symbol", "openTime", "open", "high", "low", "close", "volume", "takerBuyVolume"])
        with ThreadPoolExecutor(max_workers=6) as pool:
            minute_futures = {pool.submit(fetch_one_minute, item["symbol"]): item["symbol"] for item in selected}
            for future in as_completed(minute_futures):
                symbol = minute_futures[future]
                _, minute_rows = future.result()
                one_minute_coverage[symbol] = len(minute_rows) / max(expected_one_minute_rows, 1)
                for t in sorted(minute_rows):
                    row = minute_rows[t]
                    taker_buy = float(row[9]) if len(row) > 9 else 0.0
                    writer.writerow([symbol, t, row[1], row[2], row[3], row[4], row[5], taker_buy])
                    one_minute_count += 1

    funding_count = 0
    with gzip.open(funding_path, "wt", newline="", encoding="utf-8") as gz:
        writer = csv.writer(gz)
        writer.writerow(["symbol", "fundingTime", "fundingRate", "markPrice"])
        for item in selected:
            symbol = item["symbol"]
            marks = item["mark"]
            mark_times = sorted(marks)
            for f in item["funding"]:
                # Use the latest mark-price close at or before the settlement timestamp.
                pos = bisect.bisect_right(mark_times, f["fundingTime"]) - 1
                if pos < 0:
                    continue
                mark = float(marks[mark_times[pos]][4])
                writer.writerow([symbol, f["fundingTime"], f["fundingRate"], mark])
                funding_count += 1

    metadata = {
        "strategy_version": "2.9.16",
        "source_commit": "checked-out 2.9.16 replay branch; exact SHA is recorded by the replay test",
        "data_source": "Binance public data archive at data.binance.vision; official USD-M trade klines, mark-price klines and funding-rate ZIP files",
        "interval": "3m with aligned completed 1m execution-confirmation candles",
        "start_utc": datetime.fromtimestamp(common_list[0] / 1000, timezone.utc).isoformat(),
        "end_utc": datetime.fromtimestamp((common_list[-1] + INTERVAL_MS - 1) / 1000, timezone.utc).isoformat(),
        "lookback_days": args.lookback_days,
        "symbols_requested": args.symbols,
        "symbols_used": [x["symbol"] for x in selected],
        "symbol_coverage": {x["symbol"]: x["coverage"] for x in selected},
        "ranking": "REST ticker unavailable (451); selected current candidates by last-window 24h quote turnover proxy plus absolute 24h move. This is a survivorship/look-ahead selection bias.",
        "common_bar_count_per_symbol": len(common_list),
        "common_time_coverage": common_coverage,
        "market_rows": len(selected) * len(common_list),
        "funding_rows": funding_count,
        "one_minute_rows": one_minute_count,
        "one_minute_file": str(one_minute_path),
        "one_minute_rows": one_minute_count,
        "one_minute_coverage_by_symbol": one_minute_coverage,
        "funding_missing_months": {x["symbol"]: x["missing_funding_months"] for x in selected if x["missing_funding_months"]},
        "spread_assumption_pct": SPREAD_PROXY_PCT,
        "spread_note": "Uniform 0.05% spread proxy held constant because historic bookTicker snapshots are not included in these kline archives; not actual historical bid/ask.",
        "funding_mark_note": "Funding rate settlement mark is approximated by the last 3m mark-price close at or before calc_time.",
        "same_bar_note": "The replay resolves a 3m candle that touches both target and stop as stop-first.",
        "limitations": [
            "This archive-based universe is not a perfect reconstruction of the app's live 24h ticker selection.",
            "Historical order-book bid/ask data is unavailable in this archive; spread is a fixed proxy.",
            "Soft BTC/15m/1h/OI/order-book re-ranking is not reconstructed.",
            "1m trade candles are replayed for immediate direction confirmation; historical order-book and tick-by-tick fill sequencing remain unavailable.",
            "Current symbol list and ranking introduce survivorship/look-ahead selection bias.",
        ],
        "failed_candidates": failures,
    }
    (out_dir / "spled_2_9_15_dataset_metadata.json").write_text(
        json.dumps(metadata, indent=2), encoding="utf-8"
    )
    print(json.dumps({
        "market_file": str(market_path),
        "funding_file": str(funding_path),
        "symbols": len(selected),
        "bars_per_symbol": len(common_list),
        "market_rows": len(selected) * len(common_list),
        "funding_rows": funding_count,
        "common_coverage": common_coverage,
        "start_utc": metadata["start_utc"],
        "end_utc": metadata["end_utc"],
    }, indent=2))


if __name__ == "__main__":
    main()
