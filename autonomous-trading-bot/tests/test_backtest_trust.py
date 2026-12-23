"""Unit tests cho Run Card, breakeven fee bps, bootstrap/permutation validation, va isolated LIQ (ATB-P1-02, ATB-P2-01..03)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import backtest as BT  # noqa: E402
import perf_report as PR  # noqa: E402
import stress_harness as SH  # noqa: E402


def _make_df(closes: list[float], lows: list[float] | None = None, highs: list[float] | None = None) -> pd.DataFrame:
    n = len(closes)
    return pd.DataFrame({
        "ts": pd.date_range("2026-11-01", periods=n, freq="5min"),
        "open": closes,
        "high": highs if highs is not None else [c * 1.005 for c in closes],
        "low": lows if lows is not None else [c * 0.995 for c in closes],
        "close": closes,
        "volume": [1000.0] * n,
    })


class TestRunCard(unittest.TestCase):
    def test_run_card_deterministic_and_sensitive_to_data_change(self):
        df1 = _make_df([100.0, 101.0, 102.0])
        df2 = _make_df([100.0, 101.5, 102.0])
        res = {"V0": {"stats": {"n": 1, "wr": 1.0, "net_pf": 2.0, "exp_r": 1.0, "max_dd_pct": 0.0, "breakeven_fee_bps": 12.0}, "verdict": "PASS"}}
        c1 = BT.build_run_card({"days": 30}, {"BTC/USDT:USDT": df1}, res)
        c2 = BT.build_run_card({"days": 30}, {"BTC/USDT:USDT": df1}, res)
        c3 = BT.build_run_card({"days": 30}, {"BTC/USDT:USDT": df2}, res)
        self.assertEqual(c1["code_sha256"], c2["code_sha256"])
        self.assertEqual(c1["data_sha256"], c2["data_sha256"])
        self.assertNotEqual(c1["data_sha256"], c3["data_sha256"])
        with tempfile.TemporaryDirectory() as tmp:
            out_p = Path(tmp) / "bt.json"
            cp = BT.write_run_card(c1, out_p)
            loaded = json.loads(cp.read_text(encoding="utf-8"))
            self.assertEqual(loaded["schema_ver"], "bt_run_card_v1")
            self.assertIn("no_historical_oi_funding", loaded["limitations"])

    def test_write_run_card_rejects_nan(self):
        df1 = _make_df([100.0, 101.0])
        bad_res = {"V0": {"stats": {"n": 1, "wr": float("nan")}, "verdict": "FAIL"}}
        with self.assertRaises(ValueError):
            BT.build_run_card({}, {"BTC/USDT:USDT": df1}, bad_res)


class TestBreakevenFeeBps(unittest.TestCase):
    def test_exact_5_bps_breakeven_when_net_zero_and_rt_fee_10bps(self):
        rows = [{"pnl": 0.0, "fee": 1.0, "entry": 100.0, "qty": 10.0}]  # notional=1000, rt=2000
        fm = PR.fee_edge_metrics(rows)
        self.assertAlmostEqual(fm["breakeven_fee_bps"], 5.0, places=3)
        self.assertTrue(fm["thin_fee_edge"])
        self.assertAlmostEqual(fm["fee_drag_pct"], 100.0, places=2)

    def test_legacy_rows_without_notional_return_none(self):
        fm = PR.fee_edge_metrics([{"pnl": 5.0}])
        self.assertIsNone(fm["breakeven_fee_bps"])
        self.assertFalse(fm["thin_fee_edge"])


class TestStatisticalValidation(unittest.TestCase):
    def test_bootstrap_sharpe_ci_seeded_and_constant_series(self):
        pnls = [10.0, -4.0, 8.0, 6.0, -3.0, 12.0, 5.0, -2.0, 7.0, 9.0, 4.0, -1.0]
        r1 = SH.bootstrap_sharpe_ci(pnls, n_boot=200, seed=42)
        r2 = SH.bootstrap_sharpe_ci(pnls, n_boot=200, seed=42)
        self.assertEqual(r1, r2)
        self.assertGreater(r1["prob_positive"], 0.8)
        r_const = SH.bootstrap_sharpe_ci([5.0] * 12, n_boot=100, seed=7)
        self.assertEqual(r_const["prob_positive"], 1.0)
        self.assertIsNone(r_const["p05"])

    def test_dd_permutation_and_window_consistency(self):
        pnls = [10.0, -5.0, -5.0, 12.0, 3.0, -2.0, 8.0, -1.0]
        dp = SH.dd_permutation_pvalue(pnls, equity0=100.0, n_perm=200, seed=7)
        self.assertGreater(dp["p_value_dd"], 0.0)
        self.assertLessEqual(dp["p_value_dd"], 1.0)
        trades = [{"pnl": 100.0}] * 2 + [{"pnl": -20.0}] * 6
        wc = SH.window_consistency(trades, n_windows=4)
        self.assertEqual(wc["positive_windows"], 1)
        self.assertEqual(wc["n_windows"], 4)
        self.assertAlmostEqual(wc["ratio"], 0.25)


class TestIsolatedLiquidation(unittest.TestCase):
    def test_wide_sl_beyond_margin_triggers_liq_before_sl(self):
        # entry=100, max_leverage=5, mmr=0.005 -> LONG liq_px = 100 * (1 - 0.2 + 0.005) = 80.5
        # SL = 100 - 14 * 2.0 = 72.0 (< 80.5) => must exit LIQ before SL
        df = _make_df(
            closes=[100.0, 100.0, 85.0, 90.0],
            lows=[99.0, 99.0, 79.0, 89.0],
            highs=[101.0, 101.0, 100.0, 92.0],
        )
        sigs = [{"i": 0, "symbol": "BTC/USDT:USDT", "direction": "LONG", "atr": 2.0}]
        cfg = {"sl_mult": 14.0, "tp_mult": 69.0}
        res = BT.simulate(df, sigs, cfg, balance0=1000.0, risk_pct=0.05, max_leverage=5.0, mmr=0.005)
        self.assertEqual(len(res["trades"]), 1)
        self.assertEqual(res["trades"][0]["exit_reason"], "LIQ")

    def test_tight_sl_above_liq_still_exits_sl(self):
        df = _make_df(
            closes=[100.0, 100.0, 96.0, 98.0],
            lows=[99.5, 99.5, 95.0, 97.0],
            highs=[100.5, 100.5, 100.0, 99.0],
        )
        sigs = [{"i": 0, "symbol": "BTC/USDT:USDT", "direction": "LONG", "atr": 2.0}]
        cfg = {"sl_mult": 1.5, "tp_mult": 3.0}
        res = BT.simulate(df, sigs, cfg, balance0=1000.0, risk_pct=0.005, max_leverage=5.0, mmr=0.005)
        self.assertEqual(len(res["trades"]), 1)
        self.assertEqual(res["trades"][0]["exit_reason"], "SL")


if __name__ == "__main__":
    unittest.main()
