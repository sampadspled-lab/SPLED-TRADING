#!/usr/bin/env python3
"""Download Binance USD-M Futures 3m history from Binance's public archive."""
import concurrent.futures, csv, datetime as dt, gzip, io, json, math, os
import threading, time, urllib.error, urllib.request, zipfile
from pathlib import Path

BASE = "https://data.binance.vision/data/futures/um"
BAR_MS = 180_000
DAYS = int(os.environ.get("SPLED_REPLAY_DAYS", "90"))
LIMIT = int(os.environ.get("SPLED_REPLAY_SYMBOLS", "100"))
WORKERS = 8
OUT = Path(os.environ.get("SPLED_REPLAY_DIR", "build/replay_data"))
LOCK = threading.Lock()
LAST = 0.0

# Curated high-liquidity USD-M watchlist; non-existent/delisted contracts are skipped.
CANDIDATES = """
BTCUSDT ETHUSDT BNBUSDT SOLUSDT XRPUSDT DOGEUSDT ADAUSDT TRXUSDT LINKUSDT
AVAXUSDT BCHUSDT LTCUSDT DOTUSDT SHIBUSDT TONUSDT NEARUSDT APTUSDT OPUSDT
ARBUSDT SUIUSDT SEIUSDT INJUSDT ATOMUSDT UNIUSDT AAVEUSDT ETCUSDT ICPUSDT
FILUSDT HBARUSDT RENDERUSDT FETUSDT PEPEUSDT WIFUSDT BONKUSDT FLOKIUSDT
ENAUSDT PENDLEUSDT JUPUSDT PYTHUSDT JTOUSDT TAOUSDT ORDIUSDT CRVUSDT
LDOUSDT ONDOUSDT TRBUSDT STXUSDT RUNEUSDT CHZUSDT GALAUSDT SANDUSDT
MANAUSDT AXSUSDT IMXUSDT ZECUSDT DASHUSDT COMPUSDT SNXUSDT RSRUSDT
EOSUSDT ALGOUSDT XLMUSDT IOTAUSDT NEOUSDT KAVAUSDT CELOUSDT XTZUSDT
EGLDUSDT APEUSDT 1INCHUSDT GMXUSDT BLURUSDT STRKUSDT ZKUSDT EIGENUSDT
ENSUSDT MKRUSDT CFXUSDT ARUSDT MINAUSDT ROSEUSDT THETAUSDT VETUSDT
QTUMUSDT 1000SHIBUSDT 1000PEPEUSDT 1000BONKUSDT 1000FLOKIUSDT 1000SATSUSDT
1000RATSUSDT 1000XECUSDT CELRUSDT ANKRUSDT CHRUSDT IDUSDT MASKUSDT
ZILUSDT KSMUSDT LRCUSDT YFIUSDT SUSHIUSDT OCEANUSDT
""".split()


def get_bytes(url):
    global LAST
    for attempt in range(6):
        with LOCK:
            wait = 0.04 - (time.monotonic() - LAST)
            if wait > 0:
                time.sleep(wait)
            LAST = time.monotonic()
        request = urllib.request.Request(url, headers={"User-Agent": "SPLED-historical-replay/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=35) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code in (408, 429, 500, 502, 503, 504) and attempt < 5:
                time.sleep(min(30, 2 ** attempt))
                continue
            raise RuntimeError(f"Archive HTTP {exc.code}: {url}") from exc
        except Exception:
            if attempt == 5:
                raise
            time.sleep(min(20, 2 ** attempt))
    return None


def make_jobs(start_date, end_date):
    jobs = []
    month = start_date.replace(day=1)
    current_month = end_date.replace(day=1)
    while month < current_month:
        jobs.append(("monthly", month.strftime("%Y-%m")))
        month = dt.date(month.year + (1 if month.month == 12 else 0),
                        1 if month.month == 12 else month.month + 1, 1)
    day = current_month
    while day < end_date:
        jobs.append(("daily", day.strftime("%Y-%m-%d")))
        day += dt.timedelta(days=1)
    return jobs


def parse_zip(blob, start_ms, end_ms):
    parsed = []
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not names:
            return parsed
        with zf.open(names[0]) as raw:
            for row in csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline="")):
                if len(row) < 10:
                    continue
                try:
                    opened, closed = int(float(row[0])), int(float(row[6]))
                    vals = [float(row[i]) for i in (1, 2, 3, 4, 5, 9)]
                    if opened < start_ms or opened >= end_ms or closed >= end_ms:
                        continue
                    if not all(math.isfinite(v) for v in vals):
                        continue
                    if min(vals[0], vals[2], vals[4]) <= 0 or vals[5] < 0:
                        continue
                    parsed.append((opened, vals))
                except (ValueError, TypeError, IndexError):
                    pass
    return parsed


def download_symbol(symbol, jobs, start_ms, end_ms):
    by_time, missing = {}, 0
    for kind, period in jobs:
        name = f"{symbol}-3m-{period}.zip"
        url = f"{BASE}/{kind}/klines/{symbol}/3m/{name}"
        blob = get_bytes(url)
        if blob is None:
            missing += 1
            continue
        for opened, vals in parse_zip(blob, start_ms, end_ms):
            by_time[opened] = vals
    ordered = sorted(by_time.items())
    path = OUT / (symbol + ".csv.gz")
    with gzip.open(path, "wt", encoding="utf-8", newline="", compresslevel=3) as out:
        out.write("open_time,open,high,low,close,volume,taker_buy_volume\\n")
        for opened, vals in ordered:
            out.write(",".join([str(opened)] + [format(v, ".12g") for v in vals]) + "\\n")
    return {"symbol": symbol, "rows": len(ordered), "missing_archive_parts": missing, "file": str(path)}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc)
    end_date = now.date()
    end_ms = int(now.timestamp() * 1000) // BAR_MS * BAR_MS
    start_ms = (end_ms - DAYS * 86_400_000) // BAR_MS * BAR_MS
    start_date = dt.datetime.fromtimestamp(start_ms / 1000, dt.timezone.utc).date()
    jobs = make_jobs(start_date, end_date)
    symbols = list(dict.fromkeys(CANDIDATES))[:LIMIT]
    print(f"Binance archive: {len(symbols)} candidate symbols, {len(jobs)} monthly/daily files per symbol.", flush=True)

    results, failures = [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(download_symbol, s, jobs, start_ms, end_ms): s for s in symbols}
        for future in concurrent.futures.as_completed(futures):
            symbol = futures[future]
            try:
                item = future.result()
                results.append(item)
                print(f"{symbol}: {item['rows']} completed 3m candles; missing archive parts {item['missing_archive_parts']}", flush=True)
            except Exception as exc:
                failures.append({"symbol": symbol, "error": str(exc)})
                print(f"FAILED {symbol}: {exc}", flush=True)

    results.sort(key=lambda x: x["symbol"])
    total_rows = sum(x["rows"] for x in results)
    usable = [x for x in results if x["rows"] >= 1000]
    manifest = {
        "source": "Binance official public archive: data.binance.vision/data/futures/um",
        "interval": "3m",
        "requested_days": DAYS,
        "start_time_utc_ms": start_ms,
        "end_time_utc_ms_exclusive": end_ms,
        "selection": "Curated liquid USD-M watchlist; not dynamically sorted by live 24h scanner because Binance Futures REST was geo-restricted from the CI runner",
        "requested_symbol_limit": LIMIT,
        "candidate_symbols": len(symbols),
        "symbols_downloaded": len(usable),
        "total_completed_candles": total_rows,
        "assumed_historical_spread_pct_for_replay": 0.02,
        "failed_symbols": failures,
        "files": results
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps({k: manifest[k] for k in ("requested_days", "candidate_symbols", "symbols_downloaded", "total_completed_candles", "failed_symbols")}, indent=2), flush=True)
    if len(usable) < 25 or total_rows < 100_000:
        raise SystemExit("Insufficient historical archive data for a meaningful replay")


if __name__ == "__main__":
    main()
