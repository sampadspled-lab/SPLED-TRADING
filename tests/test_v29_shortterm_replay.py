import importlib.util
from pathlib import Path
import unittest
import numpy as np

SCRIPT = Path(".github/scripts/backtest_v29_usdm_shortterm_nonml_fix.py")
SPEC = importlib.util.spec_from_file_location("spled_shortterm_replay", SCRIPT)
replay = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(replay)


def synthetic_rows():
    bar = replay.BAR
    rows = []
    start = 1_767_225_600_000
    for i in range(18):
        rows.append([
            start + i * bar,
            100.0,
            100.5,
            99.5,
            100.0,
            200.0,
            20_000.0,
        ])
    for i in range(14, 18):
        rows[i][1] = 100.0
        rows[i][2] = 100.8
        rows[i][3] = 99.8
        rows[i][4] = 100.6
    return np.asarray(rows, dtype=np.float64)


def qualified_long():
    return {
        "time": 1_767_225_600_000 + 13 * replay.BAR,
        "symbol": "TESTUSDT",
        "side": "LONG",
        "atr_pct": 1.0,
        "volume_ratio": 2.0,
        "rsi": 56.0,
        "change_24h_pct": 2.0,
        "close_location": 0.80,
        "body_ratio": 0.60,
        "votes": 5,
        "ema15_aligned": True,
        "ema1h_aligned": True,
        "ema4h_aligned": True,
        "btc_trend": "BULL",
        "breakout_long": True,
        "breakout_short": False,
    }


class ShortTermReplayTests(unittest.TestCase):
    def test_contiguous_bar_guard_rejects_gap(self):
        rows = synthetic_rows()[14:18].copy()
        self.assertTrue(replay.bars_are_contiguous(rows, 4))
        rows[2, 0] += replay.BAR
        self.assertFalse(replay.bars_are_contiguous(rows, 4))

    def test_momentum_confirmation_accepts_qualified_long(self):
        self.assertTrue(replay.shortterm_gate(qualified_long(), "MOMENTUM_CONFIRM"))
        self.assertTrue(replay.shortterm_gate(qualified_long(), "BREAKOUT_CONFIRM"))

    def test_btc_opposing_regime_vetoes_long(self):
        signal = qualified_long()
        signal["btc_trend"] = "BEAR"
        self.assertFalse(replay.shortterm_gate(signal, "MOMENTUM_CONFIRM"))

    def test_candidate_target_exit_in_60m(self):
        rows = synthetic_rows()
        signal = qualified_long()
        trade = replay.simulate_shortterm_trade(signal, rows, 13, 0.50, 0.00075)
        self.assertIsNotNone(trade)
        self.assertEqual(trade["outcome"], "TARGET")
        self.assertGreater(trade["net_pct"], 0.0)

    def test_same_bar_target_and_stop_is_conservatively_stop_first(self):
        rows = synthetic_rows()
        rows[14, 3] = 99.0
        trade = replay.simulate_shortterm_trade(qualified_long(), rows, 13, 0.50, 0.00075)
        self.assertIsNotNone(trade)
        self.assertEqual(trade["outcome"], "SAME_BAR_STOP")
        self.assertEqual(trade["stop_hit"], 1)

    def test_mfe_mae_ignore_candles_after_exit(self):
        rows = synthetic_rows()
        rows[15, 2] = 250.0
        rows[15, 3] = 10.0
        trade = replay.simulate_shortterm_trade(qualified_long(), rows, 13, 0.50, 0.00075)
        self.assertIsNotNone(trade)
        self.assertEqual(trade["outcome"], "TARGET")
        self.assertLess(trade["MFE_60m_pct"], 2.0)
        self.assertLess(trade["MAE_60m_pct"], 2.0)

    def test_replay_has_no_machine_learning_model_dependency(self):
        source = SCRIPT.read_text(encoding="utf-8").lower()
        for forbidden in ("mlmodel", "ml_model.json", "torch", "sklearn", "tensorflow"):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
