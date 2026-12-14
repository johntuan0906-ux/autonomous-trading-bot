"""Unit tests cho NumPy reduceat multi-TF resample, mtf_trend zero-REST, candle priority, R&D causality & CSV/ASCII importer."""
from __future__ import annotations

import builtins
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backtest as BT  # noqa: E402
import indicators as IND  # noqa: E402


def _make_15m_df(n: int = 600, *, start_ms: int = 1_767_225_600_000, slope: float = 0.05) -> pd.DataFrame:
    idx = np.arange(n, dtype=float)
    ts = pd.to_datetime(start_ms + idx.astype(np.int64) * 900_000, unit="ms")
    close = 100.0 + slope * idx + 1.2 * np.sin(idx * 0.23)
    op = close - 0.15 * np.cos(idx * 0.4)
    hi = np.maximum(op, close) + 0.45 + 0.2 * np.abs(np.sin(idx))
    lo = np.minimum(op, close) - 0.45 - 0.2 * np.abs(np.cos(idx))
    vol = 500.0 + 50.0 * (idx % 7)
    return pd.DataFrame({"ts": ts, "open": op, "high": hi, "low": lo, "close": close, "volume": vol})


class TestMtfResampleAndTrend(unittest.TestCase):
    def test_resample_ohlcv_parity_vs_pandas_all_tfs(self):
        df = _make_15m_df(600)
        df_idx = df.copy()
        df_idx["dt"] = pd.to_datetime(df_idx["ts"], utc=True)
        df_idx = df_idx.set_index("dt")[["open", "high", "low", "close", "volume"]]

        rule_map = {"30m": "30min", "45m": "45min", "1h": "1h", "2h": "2h", "4h": "4h", "1d": "1D"}
        for tf, pd_rule in rule_map.items():
            got = IND.resample_ohlcv(df, tf, base_tf="15m", drop_incomplete=False)
            want = (
                df_idx.resample(pd_rule, label="left", closed="left")
                .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
                .dropna(subset=["open"])
            )
            self.assertEqual(len(got), len(want), msg=f"Length mismatch for {tf}")
            for col in ("open", "high", "low", "close", "volume"):
                max_diff = float(np.max(np.abs(got[col].to_numpy() - want[col].to_numpy())))
                self.assertLessEqual(max_diff, 1e-6, msg=f"{tf} {col} max_diff={max_diff}")

    def test_resample_ohlcv_drops_incomplete_trailing_bucket_and_rejects_upsample(self):
        # Start aligned on hour; 10 bars = two complete 1h buckets (8 bars) + 2 bars of 3rd bucket
        df = _make_15m_df(10)
        dropped = IND.resample_ohlcv(df, "1h", base_tf="15m", drop_incomplete=True)
        kept = IND.resample_ohlcv(df, "1h", base_tf="15m", drop_incomplete=False)
        self.assertEqual(len(dropped), 2)
        self.assertEqual(len(kept), 3)
        with self.assertRaises(ValueError):
            IND.resample_ohlcv(df, "5m", base_tf="15m")

    def test_mtf_trend_uses_local_15m_cache_zero_rest_and_fallbacks_when_short(self):
        df_260 = _make_15m_df(260, slope=0.15)  # 65 closed 1h bars >= 60
        df_1h = IND.resample_ohlcv(df_260, "1h", base_tf="15m", drop_incomplete=True)

        class _BoomExchange:
            def __init__(self):
                self.calls = 0

            def fetch_ohlcv(self, symbol, tf_big, limit):
                self.calls += 1
                return df_1h

        ex = _BoomExchange()
        res_local = IND.mtf_trend(ex, "BTC/USDT:USDT", "1h", 60, base_df=df_260, base_tf="15m")
        self.assertEqual(ex.calls, 0)
        self.assertEqual(res_local["bias"], 1)
        res_direct = IND.mtf_trend(ex, "BTC/USDT:USDT", "1h", 60)
        self.assertEqual(ex.calls, 1)
        self.assertEqual(res_local["bias"], res_direct["bias"])
        self.assertAlmostEqual(res_local["ema50"], res_direct["ema50"], places=6)

        # Short base_df (120 * 15m = 30 * 1h < 60) falls back cleanly to REST fetch
        df_short = df_260.iloc[:120].copy()
        res_fb = IND.mtf_trend(ex, "BTC/USDT:USDT", "1h", 60, base_df=df_short, base_tf="15m")
        self.assertEqual(ex.calls, 2)
        self.assertEqual(res_fb["bias"], res_direct["bias"])


class TestCandlePriorityAndCausalDetectors(unittest.TestCase):
    def test_candle_signal_priority_multi_bar_and_pinbar_not_swallowed(self):
        # 1) THREE_WHITE where last bar is also a big-body Marubozu (>0.85)
        df_3w = pd.DataFrame({
            "open": [10.0, 10.5, 11.0],
            "high": [10.6, 11.1, 12.02],
            "low": [9.95, 10.45, 10.98],
            "close": [10.5, 11.0, 12.0],
        })
        r_3w = IND.candle_signal(df_3w)
        self.assertEqual(r_3w["pattern"], "THREE_WHITE")
        self.assertEqual(r_3w["bias"], 0.7)

        # 2) BULL_ENGULFING where last bar has body/rng > 0.85
        df_eng = pd.DataFrame({
            "open": [10.0, 11.0, 10.1],
            "high": [10.4, 11.1, 11.42],
            "low": [9.9, 10.1, 10.08],
            "close": [9.8, 10.2, 11.4],
        })
        r_eng = IND.candle_signal(df_eng)
        self.assertEqual(r_eng["pattern"], "BULL_ENGULFING")
        self.assertEqual(r_eng["bias"], 0.7)

        # 3) Tiny-body long-lower-wick Hammer (body/rng=0.06 < 0.1, lower_w/rng=0.80 > 0.6)
        df_ham = pd.DataFrame({
            "open": [10.0, 9.9, 9.80],
            "high": [10.1, 10.0, 10.00],
            "low": [9.8, 9.7, 9.00],
            "close": [9.9, 9.8, 9.86],
        })
        r_ham = IND.candle_signal(df_ham)
        self.assertEqual(r_ham["pattern"], "HAMMER")
        self.assertEqual(r_ham["bias"], 0.6)

        # 4) Balanced cross Doji
        df_doji = pd.DataFrame({
            "open": [10.0, 10.0, 10.00],
            "high": [10.1, 10.1, 10.50],
            "low": [9.9, 9.9, 9.50],
            "close": [10.02, 9.98, 10.04],
        })
        r_doji = IND.candle_signal(df_doji)
        self.assertEqual(r_doji["pattern"], "DOJI")
        self.assertEqual(r_doji["bias"], 0.0)

    def test_offline_transpile_prefix_causality_invariance(self):
        df = _make_15m_df(180, slope=0.02)
        for cutoff in (80, 110, 140):
            pref = df.iloc[:cutoff + 1].copy()
            mut = df.iloc[:cutoff + 31].copy().reset_index(drop=True)
            mut.loc[cutoff + 1:, ["open", "high", "low", "close", "volume"]] = 99999.0

            self.assertEqual(IND.supertrend(pref), IND.supertrend(mut.iloc[:cutoff + 1]))
            self.assertEqual(IND.adx_dmi(pref), IND.adx_dmi(mut.iloc[:cutoff + 1]))
            self.assertAlmostEqual(float(IND.vwap(pref).iloc[-1]), float(IND.vwap(mut.iloc[:cutoff + 1]).iloc[-1]), places=8)
            self.assertEqual(IND.inside_bar_fakey(pref), IND.inside_bar_fakey(mut.iloc[:cutoff + 1]))
            self.assertEqual(IND.parallel_channel_bounce(pref), IND.parallel_channel_bounce(mut.iloc[:cutoff + 1]))

        # Positive bullish Fakey trigger test
        fk_df = pd.DataFrame({
            "open": [100.0, 99.0, 97.5],
            "high": [102.0, 101.0, 101.2],
            "low": [96.0, 97.0, 95.2],   # sweeps Mother low 96.0, stays <= 102.0
            "close": [98.0, 99.0, 100.2], # closes above IB mid (99.0)
        })
        self.assertEqual(IND.inside_bar_fakey(fk_df)["signal"], 1)

        # Positive bullish Parallel Channel Bounce test
        n_ch = 50
        x = np.arange(n_ch, dtype=float)
        center = 100.0 + 0.1 * x
        osc = 1.6 * np.sin(x * 0.7)
        cl = center + osc
        op = cl - 0.1
        hi = np.maximum(op, cl) + 0.35
        lo = np.minimum(op, cl) - 0.35
        # Last bar dips near lower rail and rejects bullishly below mid
        est_lower = (100.0 + 0.1 * (n_ch - 1)) - 1.7
        lo[-1] = est_lower - 0.15
        op[-1] = est_lower + 0.05
        cl[-1] = est_lower + 0.75
        hi[-1] = cl[-1] + 0.10
        ch_df = pd.DataFrame({"open": op, "high": hi, "low": lo, "close": cl, "volume": np.full(n_ch, 100.0)})
        self.assertEqual(IND.parallel_channel_bounce(ch_df)["signal"], 1)


class TestCsvAsciiImporterAndOfflineBacktest(unittest.TestCase):
    def test_csv_ascii_historical_importer_and_offline_backtest_cli(self):
        base_ms = 1_767_225_600_000
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)

            # (a) Headered UTC-ms CSV with 360 closed bars (enough for warmup=210)
            df = _make_15m_df(360, start_ms=base_ms, slope=0.04)
            # Inject an Inside Bar Fakey inside bar range 260..262 so backtest --mode fakey produces signals
            df.loc[260, ["open", "high", "low", "close"]] = [110.0, 113.0, 107.0, 109.0]
            df.loc[261, ["open", "high", "low", "close"]] = [109.2, 112.0, 108.0, 110.0]
            df.loc[262, ["open", "high", "low", "close"]] = [108.5, 112.2, 106.2, 111.5]
            df_hdr = df.copy()
            df_hdr["ts"] = (IND.to_epoch_ms(df_hdr["ts"])).astype(np.int64)
            csv_btc = d / "BTCUSDT_15m.csv"
            df_hdr.to_csv(csv_btc, index=False)
            loaded_a = BT.load_csv_klines(csv_btc, timeframe="15m")
            self.assertEqual(len(loaded_a), 360)

            # (b) Headerless 12-col Binance Vision CSV with 16-digit microseconds + 1 forming bar at now_ms
            now_ms = base_ms + 365 * 900_000
            bv_lines = []
            for r in df_hdr.itertuples(index=False):
                bv_lines.append(f"{int(r.ts) * 1000},{r.open:.4f},{r.high:.4f},{r.low:.4f},{r.close:.4f},{r.volume:.2f},0,0,10,0,0,0")
            # Append forming candle inside current incomplete 15m bucket
            bv_lines.append(f"{(now_ms - 300_000) * 1000},120.0,121.0,119.0,120.5,100.0,0,0,1,0,0,0")
            bv_path = d / "ETHUSDT_vision.csv"
            bv_path.write_text("\n".join(bv_lines), encoding="utf-8")
            loaded_b = BT.load_csv_klines(bv_path, timeframe="15m", drop_forming=True, now_ms=now_ms)
            self.assertEqual(len(loaded_b), 360)

            # (c) AmiBroker ASCII (Ticker,Date,Time,O,H,L,C,V) + 1 corrupt row (high < low)
            ascii_lines = ["Ticker,Date,Time,Open,High,Low,Close,Volume"]
            for i in range(10):
                ts_dt = pd.to_datetime(base_ms + i * 900_000, unit="ms", utc=True)
                ascii_lines.append(f"SOLUSDT,{ts_dt:%Y-%m-%d},{ts_dt:%H:%M:%S},100,102,98,101,500")
            ascii_lines.append("SOLUSDT,2026-01-01,03:00:00,100,95,99,97,500")  # corrupt high < low
            ascii_path = d / "SOLUSDT_ascii.txt"
            ascii_path.write_text("\n".join(ascii_lines), encoding="utf-8")
            loaded_c = BT.load_csv_klines(ascii_path, timeframe="15m")
            self.assertEqual(len(loaded_c), 10)

            # Run backtest CLI end-to-end offline (block ccxt import to prove 0 network/exchange init)
            out_json = d / "bt_out.json"
            real_import = builtins.__import__

            def _block_ccxt(name, *args, **kwargs):
                if name == "ccxt":
                    raise AssertionError("ccxt should not be imported in offline CSV mode")
                return real_import(name, *args, **kwargs)

            with mock.patch.object(builtins, "__import__", side_effect=_block_ccxt):
                rc = BT.main([
                    "--csv-dir", str(d),
                    "--symbols", "BTC/USDT:USDT",
                    "--tf", "15m",
                    "--mode", "fakey",
                    "--out", str(out_json),
                ])
            self.assertEqual(rc, 0)
            self.assertTrue(out_json.is_file())


if __name__ == "__main__":
    unittest.main()
