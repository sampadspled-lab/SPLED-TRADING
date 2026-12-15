#!/usr/bin/env python3
"""Train the SPLED direction model from Binance USDⓈ-M USDT perpetual Futures candles.

Features remain compatible with the Android 8-feature classifier. Labels use
only closed 15m Futures candles and a 4-candle (1-hour) forward close return.
A global chronological holdout prevents later timestamps leaking into training.
"""
import json
import os
import sys
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    classification_report,
    confusion_matrix,
)

BASE = "https://fapi.binance.com"
MARKET_TYPE = "BINANCE_USD_M_FUTURES_USDT_PERPETUAL"
INTERVAL = "15m"
INTERVAL_MS = 15 * 60 * 1000
LOOKBACK_DAYS = 90
SYMBOL_LIMIT = 30
KLINE_LIMIT = 1500
MIN_QUOTE_VOLUME = 1_000_000.0
LABEL_THRESHOLD_PCT = 0.40
LABEL_HORIZON_CANDLES = 4
FEATURES = [
    "ema_spread_pct",
    "rsi14",
    "macd_hist_pct",
    "atr14_pct",
    "volume_ratio",
    "return_1h_pct",
    "return_4h_pct",
    "return_24h_pct",
]
CLASSES = ["SHORT", "NO_TRADE", "LONG"]
EXCLUDED_BASES = {"USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "USDE", "USDS", "USTC"}
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "SPLED-TRADING-USD-M-FUTURES-ML/1.0"})


def get(path, params=None):
    """Call the documented USDⓈ-M REST host and respect rate-limit responses."""
    errors = []
    for attempt in range(5):
        try:
            response = SESSION.get(BASE + path, params=params, timeout=30)
            if response.status_code in (418, 429):
                wait = min(60, 5 * (attempt + 1))
                print(f"Binance Futures rate limited ({response.status_code}); waiting {wait}s", flush=True)
                time.sleep(wait)
                continue
            if response.status_code >= 500:
                errors.append(f"HTTP {response.status_code}")
                time.sleep(2 + attempt * 2)
                continue
            response.raise_for_status()
            return response.json()
        except requests.RequestException as exc:
            errors.append(f"{type(exc).__name__}: {str(exc)[:160]}")
            time.sleep(1 + attempt * 2)
        except ValueError as exc:
            errors.append(f"Invalid JSON: {str(exc)[:120]}")
            break
    raise RuntimeError(f"USDⓈ-M Futures API failed for {path}: {' | '.join(errors[-5:])}")


def ema(series, period):
    values = series.to_numpy(dtype=float)
    out = np.full(len(values), np.nan)
    valid = np.flatnonzero(np.isfinite(values))
    if len(valid) < period:
        return pd.Series(out, index=series.index)
    start = int(valid[0])
    seed_end = start + period
    if seed_end > len(values) or not np.isfinite(values[start:seed_end]).all():
        return pd.Series(out, index=series.index)
    alpha = 2.0 / (period + 1.0)
    current = float(np.mean(values[start:seed_end]))
    out[seed_end - 1] = current
    for index in range(seed_end, len(values)):
        if np.isfinite(values[index]):
            current = values[index] * alpha + current * (1.0 - alpha)
            out[index] = current
    return pd.Series(out, index=series.index)


def rsi(series, period=14):
    delta = series.diff()
    gains = delta.clip(lower=0)
    losses = (-delta.clip(upper=0))
    avg_gain = gains.rolling(period).mean()
    avg_loss = losses.rolling(period).mean()
    relative_strength = avg_gain / avg_loss.replace(0, np.nan)
    result = 100 - 100 / (1 + relative_strength)
    return result.where(avg_loss != 0, 100.0)


def features_for(data):
    close = data.close
    high = data.high
    low = data.low
    volume = data.volume
    fast = ema(close, 9)
    slow = ema(close, 21)
    macd = ema(close, 12) - ema(close, 26)
    macd_signal = ema(macd, 9)
    previous_close = close.shift(1)
    true_range = pd.concat(
        [(high - low), (high - previous_close).abs(), (low - previous_close).abs()],
        axis=1,
    ).max(axis=1)
    average_true_range = true_range.rolling(14).mean()
    average_volume = volume.shift(1).rolling(20).mean()

    result = pd.DataFrame(index=data.index)
    result["ema_spread_pct"] = (fast / slow - 1) * 100
    result["rsi14"] = rsi(close)
    result["macd_hist_pct"] = (macd - macd_signal) / close * 100
    result["atr14_pct"] = average_true_range / close * 100
    result["volume_ratio"] = volume / average_volume
    result["return_1h_pct"] = (close / close.shift(4) - 1) * 100
    result["return_4h_pct"] = (close / close.shift(16) - 1) * 100
    result["return_24h_pct"] = (close / close.shift(96) - 1) * 100
    return result.replace([np.inf, -np.inf], np.nan)


def eligible_symbols():
    exchange = get("/fapi/v1/exchangeInfo")
    allowed = {
        item["symbol"]
        for item in exchange.get("symbols", [])
        if item.get("status") == "TRADING"
        and item.get("contractType") == "PERPETUAL"
        and item.get("quoteAsset") == "USDT"
        and item.get("marginAsset") == "USDT"
        and item.get("baseAsset") not in EXCLUDED_BASES
    }

    tickers = get("/fapi/v1/ticker/24hr")
    ranked = [
        item for item in tickers
        if item.get("symbol") in allowed
        and float(item.get("quoteVolume", 0) or 0) >= MIN_QUOTE_VOLUME
    ]
    ranked.sort(key=lambda item: float(item.get("quoteVolume", 0) or 0), reverse=True)
    return ranked[:SYMBOL_LIMIT]


def fetch_history(symbol, start_ms, end_ms):
    rows = []
    cursor = start_ms
    pages = 0
    while cursor < end_ms:
        batch = get(
            "/fapi/v1/klines",
            {
                "symbol": symbol,
                "interval": INTERVAL,
                "startTime": cursor,
                "endTime": end_ms,
                "limit": KLINE_LIMIT,
            },
        )
        if not batch:
            break
        rows.extend(batch)
        last_open_time = int(batch[-1][0])
        next_cursor = last_open_time + INTERVAL_MS
        if next_cursor <= cursor:
            raise RuntimeError(f"Pagination did not advance for {symbol}")
        cursor = next_cursor
        pages += 1
        if pages > 12:
            raise RuntimeError(f"Unexpectedly many Futures kline pages for {symbol}")
        # Keep average request weight below the documented per-minute budget.
        time.sleep(0.45)

    if not rows:
        raise RuntimeError(f"No Futures candles returned for {symbol}")

    frame = pd.DataFrame(
        rows,
        columns=[
            "open_time", "open", "high", "low", "close", "volume",
            "close_time", "quote_volume", "trades", "taker_buy_base",
            "taker_buy_quote", "ignore",
        ],
    )
    frame = frame.drop_duplicates(subset=["open_time"]).sort_values("open_time")
    for column in ["open", "high", "low", "close", "volume"]:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame["open_time"] = pd.to_numeric(frame["open_time"], errors="coerce")
    frame["close_time"] = pd.to_numeric(frame["close_time"], errors="coerce")
    frame = frame.dropna(subset=["open_time", "close_time", "open", "high", "low", "close", "volume"])
    # Never train from the currently forming 15m Futures candle.
    now_ms = int(time.time() * 1000)
    frame = frame[frame.close_time < now_ms].reset_index(drop=True)
    if len(frame) < 2_000:
        raise RuntimeError(f"Only {len(frame)} closed Futures candles available")
    return frame


def main():
    os.makedirs("app/src/main/assets", exist_ok=True)
    os.makedirs("ml/output", exist_ok=True)
    print("Market: Binance USDⓈ-M USDT perpetual Futures", flush=True)
    print(f"Fetching up to {LOOKBACK_DAYS} days of closed {INTERVAL} Futures candles...", flush=True)

    end_ms = int(time.time() * 1000)
    start_ms = end_ms - LOOKBACK_DAYS * 24 * 60 * 60 * 1000
    symbols = eligible_symbols()
    print(f"Eligible USDT-margined perpetuals selected: {len(symbols)}", flush=True)

    samples = []
    failures = []
    for number, ticker in enumerate(symbols, start=1):
        symbol = ticker["symbol"]
        try:
            candles = fetch_history(symbol, start_ms, end_ms)
            features = features_for(candles)
            forward_return = (candles.close.shift(-LABEL_HORIZON_CANDLES) / candles.close - 1) * 100
            labels = np.where(
                forward_return >= LABEL_THRESHOLD_PCT,
                "LONG",
                np.where(forward_return <= -LABEL_THRESHOLD_PCT, "SHORT", "NO_TRADE"),
            )
            part = features.copy()
            part["label"] = labels
            part["timestamp"] = candles.open_time
            part["symbol"] = symbol
            part = part.dropna(subset=FEATURES + ["timestamp"])
            # Drop the final four candles with unavailable forward labels.
            last_labelable_open = float(candles.open_time.iloc[-LABEL_HORIZON_CANDLES])
            part = part[part.timestamp < last_labelable_open]
            if len(part) < 1_000:
                raise RuntimeError(f"Not enough feature/label rows after warm-up: {len(part)}")
            samples.append(part)
            print(
                f"[{number}/{len(symbols)}] {symbol}: {len(candles)} closed candles, {len(part)} labelled rows",
                flush=True,
            )
        except Exception as exc:
            failures.append({"symbol": symbol, "error": str(exc)[:180]})
            print(f"[{number}/{len(symbols)}] {symbol}: skipped ({str(exc)[:120]})", flush=True)

    if len(samples) < 10:
        raise RuntimeError(f"Only {len(samples)} usable Futures symbols; need at least 10")

    data = pd.concat(samples, ignore_index=True).sort_values("timestamp")
    cutoff = float(data.timestamp.quantile(0.80))
    train = data[data.timestamp < cutoff - LABEL_HORIZON_CANDLES * INTERVAL_MS]
    test = data[data.timestamp > cutoff]
    if len(train) < 20_000 or len(test) < 5_000:
        raise RuntimeError(f"Insufficient chronological Futures holdout data: train={len(train)} test={len(test)}")
    if train.label.nunique() < 3 or test.label.nunique() < 3:
        raise RuntimeError("Chronological train and validation partitions must contain all 3 labels")

    pipeline = Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            (
                "model",
                LogisticRegression(
                    max_iter=1500,
                    class_weight="balanced",
                    C=0.35,
                    solver="lbfgs",
                ),
            ),
        ]
    )
    pipeline.fit(train[FEATURES], train.label)
    predictions = pipeline.predict(test[FEATURES])
    accuracy = accuracy_score(test.label, predictions)
    balanced_accuracy = balanced_accuracy_score(test.label, predictions)

    model = pipeline.named_steps["model"]
    scaler = pipeline.named_steps["scaler"]
    imputer = pipeline.named_steps["imputer"]
    payload = {
        "model_type": "standardized_multinomial_logistic_regression",
        "market_type": MARKET_TYPE,
        "data_source": BASE,
        "version": "2.9.1-usdm-90d",
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
        "timeframe": INTERVAL,
        "lookback_days": LOOKBACK_DAYS,
        "label_horizon": "1 hour (4 x 15m Futures candles)",
        "label_threshold_pct": LABEL_THRESHOLD_PCT,
        "features": FEATURES,
        "classes": list(model.classes_),
        "impute_median": imputer.statistics_.tolist(),
        "mean": scaler.mean_.tolist(),
        "scale": scaler.scale_.tolist(),
        "coef": model.coef_.tolist(),
        "intercept": model.intercept_.tolist(),
        "minimum_class_confidence": 0.40,
        "training_rows": int(len(train)),
        "validation_rows": int(len(test)),
        "validation_accuracy": float(accuracy),
        "validation_balanced_accuracy": float(balanced_accuracy),
        "validation_class_report": classification_report(
            test.label, predictions, output_dict=True, zero_division=0
        ),
        "validation_confusion_matrix": confusion_matrix(
            test.label, predictions, labels=list(model.classes_)
        ).tolist(),
        "validation_classes": list(model.classes_),
        "train_start_utc": datetime.fromtimestamp(float(train.timestamp.min()) / 1000, timezone.utc).isoformat(),
        "train_end_utc": datetime.fromtimestamp(float(train.timestamp.max()) / 1000, timezone.utc).isoformat(),
        "validation_start_utc": datetime.fromtimestamp(float(test.timestamp.min()) / 1000, timezone.utc).isoformat(),
        "validation_end_utc": datetime.fromtimestamp(float(test.timestamp.max()) / 1000, timezone.utc).isoformat(),
        "symbols_requested": len(symbols),
        "symbols_used": len(samples),
        "symbols_failed": failures,
    }

    model_path = "app/src/main/assets/ml_model.json"
    with open(model_path, "w", encoding="utf-8") as file:
        json.dump(payload, file, separators=(",", ":"))
    with open("ml/output/futures_validation_report.json", "w", encoding="utf-8") as file:
        json.dump(payload, file, indent=2)
    data.sample(n=min(20_000, len(data)), random_state=7).sort_values("timestamp").to_csv(
        "ml/output/futures_training_dataset_sample.csv", index=False
    )

    print(
        json.dumps(
            {
                "market_type": MARKET_TYPE,
                "lookback_days": LOOKBACK_DAYS,
                "train_rows": len(train),
                "validation_rows": len(test),
                "accuracy": accuracy,
                "balanced_accuracy": balanced_accuracy,
                "symbols_used": len(samples),
                "symbols_failed": len(failures),
            },
            indent=2,
        ),
        flush=True,
    )
    if balanced_accuracy < 0.40:
        print(
            "WARNING: USD-M Futures holdout balanced accuracy is below 40%; "
            "the Android app will disable this model and use technical ranking only.",
            file=sys.stderr,
            flush=True,
        )


if __name__ == "__main__":
    main()
