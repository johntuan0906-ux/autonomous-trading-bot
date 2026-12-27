"""Tests for tools/colab_quant_pack.py and notebooks/colab_gpu_quant_sweep.ipynb."""
from __future__ import annotations

import json
import math
import random
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import colab_quant_pack as CQP  # noqa: E402
import learner as L  # noqa: E402


def _synthetic_ohlcv(n: int = 360, seed: int = 42, drift: float = 0.001) -> pd.DataFrame:
    rnd = random.Random(seed)
    ts0 = 1760000000000
    px = 100.0
    rows = []
    for i in range(n):
        ret = drift + (rnd.random() - 0.5) * 0.02
        o = px
        c = max(1.0, o * (1.0 + ret))
        hi = max(o, c) * (1.0 + rnd.random() * 0.006)
        lo = min(o, c) * (1.0 - rnd.random() * 0.006)
        vol = 1000.0 + rnd.random() * 500.0
        rows.append({"ts": ts0 + i * 3600_000, "open": o, "high": hi, "low": lo, "close": c, "volume": vol})
        px = c
    return pd.DataFrame(rows)


def _synthetic_trades(n: int = 120, *, signal: bool = False, seed: int = 7) -> list[dict]:
    rnd = random.Random(seed)
    out = []
    t0 = 1760000000.0
    for i in range(n):
        feats = {k: round((rnd.random() - 0.5) * 2.0, 4) for k in L.FEATURES}
        if signal:
            x = 1.0 if i % 2 == 0 else -1.0
            feats[L.FEATURES[0]] = x
            won = (x > 0 and rnd.random() < 0.85) or (x < 0 and rnd.random() < 0.15)
        else:
            won = rnd.random() < 0.5
        pnl = 2.0 if won else -2.0
        out.append({
            "pair": "SOL/USDT:USDT",
            "direction": "LONG",
            "entry_ts": t0 + i * 3600.0,
            "exit_ts": t0 + i * 3600.0 + 1800.0,
            "pnl": pnl,
            "r_mult": 1.0 if won else -1.0,
            "reason": "TP" if won else "SL",
            "feats": feats,
        })
    return out


class TestColabQuantPack(unittest.TestCase):
    def test_secret_scanner_blocks_all_sensitive_patterns(self):
        self.assertEqual(CQP.scan_text_for_secrets("clean quant payload"), [])
        self.assertIn("google_api_key", CQP.scan_text_for_secrets("AIzaSyD-1234567890abcdefghijklmno"))
        self.assertIn("google_oauth_token", CQP.scan_text_for_secrets("ya29.a0AfH6SMBx1234567890abcdef"))
        self.assertIn("sk_api_key", CQP.scan_text_for_secrets("sk-proj-1234567890abcdef"))
        self.assertIn("telegram_bot_token", CQP.scan_text_for_secrets("https://api.telegram.org/bot123456:ABCDEFGHijkl"))
        self.assertIn("env_secret_assign", CQP.scan_text_for_secrets("GEMINI_API_KEY=abc123\n"))

    def test_export_bundle_clean_zip_and_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "logs").mkdir()
            (root / "logs" / "journal.jsonl").write_text("", encoding="utf-8")
            (root / "tools").mkdir()
            for rel in CQP.BUNDLE_MODULES + CQP.BUNDLE_DATA_FILES:
                dst = root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes((ROOT / rel).read_bytes())
            zpath = root / "logs" / "colab_bundle.zip"
            rep = CQP.export_bundle(zpath, target="testnet", root_dir=root)
            self.assertTrue(zpath.is_file())
            self.assertGreater(rep["bytes"], 0)
            with zipfile.ZipFile(zpath, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("manifest.json", names)
                self.assertIn("data/testnet_trades.json", names)
                self.assertIn("backtest.py", names)
                self.assertIn("entry_model.py", names)
                self.assertIn("scorecard/entry_scorecard.json", names)
                self.assertFalse(any(".env" in n for n in names))
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                self.assertEqual(manifest["schema_ver"], CQP.SCHEMA_BUNDLE)
                for fn in manifest["files"]:
                    self.assertEqual(CQP.scan_text_for_secrets(zf.read(fn).decode("utf-8", errors="replace")), [])

    def test_bootstrap_stress_deterministic_cpu(self):
        rs = [1.5, -1.0, 2.0, -1.0, 0.5, -1.0, 1.2, -0.8] * 5
        r1 = CQP.gpu_or_cpu_bootstrap_stress(rs, n_paths=400, n_trades=40, seed=7)
        r2 = CQP.gpu_or_cpu_bootstrap_stress(rs, n_paths=400, n_trades=40, seed=7)
        self.assertEqual(r1, r2)
        self.assertEqual(r1["n_rs"], len(rs))
        self.assertTrue(0.0 <= r1["p_final_neg"] <= 1.0)
        self.assertTrue(0.0 <= r1["dd_perm_pvalue"] <= 1.0)

    def test_learner_grid_neutral_on_noise_and_passes_on_signal(self):
        noise_res = CQP.fit_learner_grid_gpu_or_cpu(
            _synthetic_trades(120, signal=False, seed=11),
            l2_grid=(0.5, 2.0),
            half_life_grid=(0.0,),
            r_weight_grid=(False,),
            iters=120,
        )
        self.assertEqual(noise_res["n_configs"], 2)
        self.assertEqual(set(noise_res["w"].keys()), set(L.FEATURES))

        sig_res = CQP.fit_learner_grid_gpu_or_cpu(
            _synthetic_trades(140, signal=True, seed=13),
            l2_grid=(0.05, 0.2),
            half_life_grid=(0.0,),
            r_weight_grid=(False,),
            iters=200,
        )
        self.assertTrue(sig_res["passed_gate"])
        self.assertFalse(sig_res["neutral"])
        self.assertGreater(sig_res["metrics"]["delta_logloss"], 0.0)

    def test_walk_forward_sweep_and_import_validation(self):
        frames = {"BTC/USDT:USDT": _synthetic_ohlcv(320, seed=3, drift=0.002)}
        sw = CQP.walk_forward_sweep(
            frames,
            train_frac=0.70,
            modes=("baseline",),
            alpha_grid=(0.01,),
            score_grid=(0.0,),
            variants={"V0": dict(sl_mult=1.5, tp_mult=3.0, partial_at_r=0.0, partial_pct=0.5, be_at_r=0.0, trail_atr_mult=0.0)},
            top_k=1,
            bootstrap_paths=200,
            warmup=210,
        )
        self.assertEqual(sw["n_symbols"], 1)
        self.assertEqual(sw["n_evaluated"], 1)
        self.assertEqual(len(sw["top_oos"]), 1)
        self.assertTrue(math.isfinite(sw["top_oos"][0]["oos_stats"]["pf_r"]))

        with tempfile.TemporaryDirectory() as td:
            res_file = Path(td) / "colab_result.json"
            # Reject NaN
            res_file.write_text('{"schema_ver":"colab_quant_result_v1","x":NaN}', encoding="utf-8")
            self.assertFalse(CQP.validate_import_result(res_file)["ok"])

            # Reject bad schema
            res_file.write_text('{"schema_ver":"wrong"}', encoding="utf-8")
            self.assertFalse(CQP.validate_import_result(res_file)["ok"])

            # Valid passing result
            sig_l = CQP.fit_learner_grid_gpu_or_cpu(
                _synthetic_trades(140, signal=True, seed=13),
                l2_grid=(0.05,), half_life_grid=(0.0,), r_weight_grid=(False,), iters=200
            )
            payload = {
                "schema_ver": CQP.SCHEMA_RESULT,
                "walk_forward_sweep": sw,
                "learners": {"testnet": sig_l},
            }
            res_file.write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")
            v = CQP.validate_import_result(res_file)
            self.assertTrue(v["ok"])
            self.assertEqual(v["valid_learners"], ["testnet"])

            # Refuse atb-live write
            live_fake = Path(td) / "atb-live"
            live_fake.mkdir()
            ref = CQP.apply_validated_learner(v, live_fake, learner_key="testnet", allow_live=False)
            self.assertFalse(ref["applied"])

            # Apply to testnet dir with backup
            tn_fake = Path(td) / "testnet"
            (tn_fake / "logs").mkdir(parents=True)
            (tn_fake / "logs" / "learner.json").write_text('{"w":{},"b":0.0,"n":1}', encoding="utf-8")
            app = CQP.apply_validated_learner(v, tn_fake, learner_key="testnet", allow_live=False)
            self.assertTrue(app["applied"])
            self.assertIsNotNone(app["backup"])
            ol = L.OnlineLearner(str(tn_fake / "logs" / "learner.json"))
            self.assertEqual(ol.n_updates, sig_l["n_updates"])

    def test_notebook_valid_and_compiles(self):
        nb_path = ROOT / "notebooks" / "colab_gpu_quant_sweep.ipynb"
        self.assertTrue(nb_path.is_file())
        nb = json.loads(nb_path.read_text(encoding="utf-8"))
        self.assertEqual(nb.get("nbformat"), 4)
        cells = nb.get("cells") or []
        self.assertGreaterEqual(len(cells), 6)
        code_cells = [c for c in cells if c.get("cell_type") == "code"]
        self.assertGreaterEqual(len(code_cells), 5)
        for i, cell in enumerate(code_cells):
            src = "".join(cell.get("source") or [])
            self.assertTrue(src.strip())
            compile(src, f"colab_cell_{i}", "exec")

    def test_api_ban_check_and_fetch_drops_forming_candle(self):
        import io
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "logs").mkdir()
            (root / "logs" / "api_ban.json").write_text(
                json.dumps({"until": 2000.0, "readable": "future"}), encoding="utf-8"
            )
            ok_b, why_b = CQP.check_api_ban_clear(root, now=1000.0)
            self.assertFalse(ok_b)
            self.assertIn("future", why_b)
            with self.assertRaises(RuntimeError):
                CQP.fetch_public_klines("BTC/USDT:USDT", root_dir=root, now_ms=1000_000)

            # Clear ban -> verify forming candle (closeTime >= now_ms) is dropped
            (root / "logs" / "api_ban.json").write_text(
                json.dumps({"until": 500.0}), encoding="utf-8"
            )
            self.assertTrue(CQP.check_api_ban_clear(root, now=1000.0)[0])
            now_ms = 1_760_003_600_000
            rows = [
                [now_ms - 7_200_000, "100", "105", "99", "104", "10", now_ms - 3_600_001],
                [now_ms - 3_600_000, "104", "106", "103", "105", "12", now_ms + 1000],
            ]

            class _Resp(io.BytesIO):
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    self.close()

            df = CQP.fetch_public_klines(
                "BTC/USDT:USDT", interval="1h", days=1, sleep_sec=0.0,
                root_dir=root, now_ms=now_ms,
                opener=lambda url, timeout=20.0: _Resp(json.dumps(rows).encode("utf-8")),
            )
            self.assertEqual(len(df), 1)
            self.assertEqual(float(df["close"].iloc[0]), 104.0)

    def test_run_end_to_end_sweep_writes_valid_result(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "logs").mkdir()
            (root / "logs" / "journal.jsonl").write_text("", encoding="utf-8")
            out_p = root / "logs" / "colab_result.json"
            rep = CQP.run_end_to_end_sweep(
                symbols=("BTC/USDT:USDT",),
                timeframe="1h",
                days=30,
                out_result=out_p,
                top_k=1,
                bootstrap_paths=200,
                frames_override={"BTC/USDT:USDT": _synthetic_ohlcv(340, seed=5)},
                root_dir=root,
                learner_targets=("testnet",),
            )
            self.assertTrue(out_p.is_file())
            self.assertEqual(rep["n_symbols"], 1)
            v = CQP.validate_import_result(out_p)
            self.assertTrue(v["ok"])

    def test_cli_flags_modes_variants_alphas_scores(self):
        import io
        from contextlib import redirect_stdout
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "logs").mkdir()
            (root / "logs" / "journal.jsonl").write_text("", encoding="utf-8")
            out_p = root / "logs" / "sweep_cli.json"
            df = _synthetic_ohlcv(340, seed=5, drift=0.002)
            buf = io.StringIO()
            with mock.patch.object(CQP, "ROOT", root), \
                 mock.patch.object(CQP, "fetch_public_klines", return_value=df), \
                 mock.patch.object(CQP, "extract_sanitized_trades", return_value=[]), \
                 redirect_stdout(buf):
                rc = CQP.main([
                    "--run-sweep",
                    "--tf", "1h",
                    "--days", "30",
                    "--symbols", "BTC/USDT:USDT",
                    "--modes", "baseline,st_adx",
                    "--variants", "V4_hien_tai_14_69,V5_hep_6_12",
                    "--alphas", "0.05,0.10",
                    "--scores", "0.0,60.0",
                    "--workers", "1",
                    "--top-k", "4",
                    "--result-out", str(out_p),
                    "--json",
                ])
            self.assertEqual(rc, 0)
            self.assertTrue(out_p.is_file())
            v = CQP.validate_import_result(out_p)
            self.assertTrue(v["ok"])
            sw = v["data"]["walk_forward_sweep"]
            self.assertEqual(sw["n_evaluated"], 16)
            for item in sw["top_oos"]:
                self.assertIn(item["mode"], ("baseline", "st_adx"))
                self.assertIn(item["variant"], ("V4_hien_tai_14_69", "V5_hep_6_12"))
                self.assertIn("window_consistency", item)

        with self.assertRaises(ValueError):
            CQP._resolve_variants(("NO_SUCH_VARIANT",))

    def test_window_consistency_gate_3_of_4(self):
        from unittest import mock
        import backtest as BT

        df = _synthetic_ohlcv(320, seed=3, drift=0.001)
        frames = {"BTC/USDT:USDT": df}

        def _mk_trades(pnls_rs: list[tuple[float, float]]) -> list[dict]:
            return [
                {"i": idx * 5, "bars": 2, "pnl": p, "r": r, "qty": 1.0, "entry": 100.0, "fee": 0.01}
                for idx, (p, r) in enumerate(pnls_rs)
            ]

        # 2/4 positive windows (even with strong overall PF) -> must FAIL gate
        trades_2_of_4 = _mk_trades([
            (5.0, 2.0), (5.0, 2.0),
            (-1.0, -0.5), (-1.0, -0.5),
            (-1.0, -0.5), (-1.0, -0.5),
            (5.0, 2.0), (5.0, 2.0),
        ])
        # 3/4 positive windows -> must PASS gate
        trades_3_of_4 = _mk_trades([
            (5.0, 2.0), (5.0, 2.0),
            (5.0, 2.0), (5.0, 2.0),
            (-1.0, -0.5), (-1.0, -0.5),
            (5.0, 2.0), (5.0, 2.0),
        ])

        def _run_with_oos_trades(oos_trades):
            call_idx = {"n": 0}

            def _sim(sim_df, sigs, cfg, **kw):
                call_idx["n"] += 1
                if call_idx["n"] == 1:
                    t_list = _mk_trades([(2.0, 1.0)] * 10)
                else:
                    t_list = oos_trades
                return {
                    "trades": t_list,
                    "equity": [1000.0, 1000.0 + sum(t["pnl"] for t in t_list)],
                    "stats": BT.stats(t_list, [1000.0, 1010.0], 1000.0),
                }

            with mock.patch.object(BT, "simulate", side_effect=_sim):
                return CQP.walk_forward_sweep(
                    frames,
                    modes=("baseline",),
                    alpha_grid=(0.01,),
                    score_grid=(0.0,),
                    variants={"V0": BT.VARIANTS["V0_baseline_1.5_3"]},
                    top_k=1,
                    bootstrap_paths=50,
                    min_oos_trades=8,
                    min_pf_r=1.1,
                    min_pf_pnl=1.05,
                    min_breakeven_bps=5.0,
                    warmup=210,
                    workers=1,
                )

        sw_fail = _run_with_oos_trades(trades_2_of_4)
        rec_fail = sw_fail["top_oos"][0]
        self.assertEqual(rec_fail["window_consistency"]["n_windows"], 4)
        self.assertEqual(rec_fail["window_consistency"]["positive_windows"], 2)
        self.assertFalse(rec_fail["passes_live_ready_gate"])

        sw_pass = _run_with_oos_trades(trades_3_of_4)
        rec_pass = sw_pass["top_oos"][0]
        self.assertEqual(rec_pass["window_consistency"]["n_windows"], 4)
        self.assertEqual(rec_pass["window_consistency"]["positive_windows"], 3)
        self.assertTrue(rec_pass["passes_live_ready_gate"])

    def test_calibrate_min_edge_causal_pass_fallback_and_zero_lookahead(self):
        import random

        def _mk_rich_trades(n: int = 300, *, flip_holdout: bool = False, seed: int = 19) -> list[dict]:
            rnd = random.Random(seed)
            t0 = 1760000000.0
            out = []
            cut = int(n * 0.80)
            for i in range(n):
                feats = {k: 0.0 for k in L.FEATURES}
                # Negative tail (x=-1.0) loses -1.2R; positive tail (x=+1.0) wins +1.5R
                x = -1.0 if (i % 3 == 0) else 1.0
                feats[L.FEATURES[0]] = x
                if flip_holdout and i >= cut:
                    won = x < 0
                else:
                    won = (x > 0 and rnd.random() < 0.85) or (x < 0 and rnd.random() < 0.15)
                r_val = 1.5 if won else -1.2
                out.append({
                    "pair": "BTC/USDT:USDT",
                    "direction": "LONG",
                    "entry_ts": t0 + i * 3600.0,
                    "exit_ts": t0 + i * 3600.0 + 1800.0,
                    "pnl": r_val * 2.0,
                    "r_mult": r_val,
                    "reason": "TP" if won else "SL",
                    "feats": feats,
                })
            return out

        # 1. Passing case
        tr_pass = _mk_rich_trades(300, flip_holdout=False, seed=19)
        cal_ok = CQP.calibrate_min_edge_causal(tr_pass, l2=0.1, iters=250)
        self.assertTrue(cal_ok["edge_calibrated"], cal_ok)
        self.assertGreaterEqual(cal_ok["holdout_metrics"]["n_blocked_test"], 10)
        self.assertLess(cal_ok["holdout_metrics"]["blocked_avg_r"], 0.0)
        self.assertGreater(cal_ok["holdout_metrics"]["allowed_avg_r"], 0.0)
        self.assertGreater(cal_ok["holdout_metrics"]["allowed_avg_r"], cal_ok["holdout_metrics"]["blocked_avg_r"])

        # 2. Zero-lookahead: flipping ONLY holdout must NOT alter sub-train/val cutoff choice
        tr_flip = _mk_rich_trades(300, flip_holdout=True, seed=19)
        cal_flip = CQP.calibrate_min_edge_causal(tr_flip, l2=0.1, iters=250)
        self.assertEqual(cal_flip["n_sub_train"], cal_ok["n_sub_train"])
        self.assertEqual(cal_flip["n_val"], cal_ok["n_val"])
        self.assertEqual(cal_flip["val_metrics"], cal_ok["val_metrics"])
        self.assertEqual(cal_flip["candidate_min_edge"], cal_ok["candidate_min_edge"])
        # Holdout flipped -> must fall back strictly to -0.30 / False
        self.assertFalse(cal_flip["edge_calibrated"])
        self.assertAlmostEqual(cal_flip["min_edge"], -0.30, places=4)

        # 3. Fallback when n_blocked_test < 10
        cal_blk = CQP.calibrate_min_edge_causal(tr_pass, l2=0.1, iters=250, min_blocked_test=999)
        self.assertFalse(cal_blk["edge_calibrated"])
        self.assertAlmostEqual(cal_blk["min_edge"], -0.30, places=4)

        # 4. Fallback on insufficient samples
        cal_small = CQP.calibrate_min_edge_causal(tr_pass[:30])
        self.assertFalse(cal_small["edge_calibrated"])
        self.assertAlmostEqual(cal_small["min_edge"], -0.30, places=4)

    def test_apply_validated_learner_persists_min_edge_and_allow_nan_false(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "logs").mkdir(parents=True)
            (root / "logs" / "learner.json").write_text('{"w":{},"b":0.0,"n":1}', encoding="utf-8")

            w = {k: (0.2 if k == L.FEATURES[0] else 0.0) for k in L.FEATURES}
            res = {
                "ok": True,
                "data": {
                    "learners": {
                        "testnet": {
                            "passed_gate": True,
                            "w": w,
                            "b": 0.1,
                            "n_updates": 240,
                            "min_edge": -0.15,
                            "edge_calibrated": True,
                            "metrics": {"l2": 0.1},
                            "edge_calibration": {"reason": "ok"},
                        }
                    }
                },
            }
            app = CQP.apply_validated_learner(res, root, learner_key="testnet", allow_live=False)
            self.assertTrue(app["applied"])
            saved = json.loads((root / "logs" / "learner.json").read_text(encoding="utf-8"))
            self.assertAlmostEqual(saved["refit"]["min_edge"], -0.15, places=4)
            self.assertTrue(saved["refit"]["edge_calibrated"])

            # Non-calibrated falls back to -0.30
            res["data"]["learners"]["testnet"]["edge_calibrated"] = False
            res["data"]["learners"]["testnet"]["min_edge"] = -0.05
            app2 = CQP.apply_validated_learner(res, root, learner_key="testnet", allow_live=False)
            self.assertTrue(app2["applied"])
            saved2 = json.loads((root / "logs" / "learner.json").read_text(encoding="utf-8"))
            self.assertAlmostEqual(saved2["refit"]["min_edge"], -0.30, places=4)
            self.assertFalse(saved2["refit"]["edge_calibrated"])

            # allow_nan=False rejects NaN
            with self.assertRaises(ValueError):
                CQP._sanitize_json_obj({"bad": float("nan")})

    def test_fetch_vision_klines_8col_zip_drop_forming_404_and_oversize(self):
        import datetime as dt
        import io
        import urllib.error
        import numpy as np
        import entry_model as EM

        # 2026-12-03 12:10 UTC (mid-candle of 12:00..12:15)
        cur_ms = int(dt.datetime(2026, 12, 3, 12, 10, tzinfo=dt.timezone.utc).timestamp() * 1000)
        b0 = int(dt.datetime(2026, 11, 30, 23, 45, tzinfo=dt.timezone.utc).timestamp() * 1000)
        b1 = int(dt.datetime(2026, 12, 1, 0, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)
        b2 = int(dt.datetime(2026, 12, 2, 0, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)
        forming_ts = int(dt.datetime(2026, 12, 3, 12, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)

        def _mk_zip(csv_name: str, text: str) -> bytes:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(csv_name, text)
            return buf.getvalue()

        class _Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.close()

        monthly_csv = (
            "open_time,open,high,low,close,volume,close_time,quote_volume,count,taker_buy_volume,taker_buy_quote_volume,ignore\n"
            f"{b0},100,102,99,101,10,{b0 + 899999},1010,5,6,600,0\n"
        )
        daily1_csv = (
            f"{b1},101,103,100,102,20,{b1 + 899999},2040,8,12,1224,0\n"
            f"{b1},101,103,100,102.5,22,{b1 + 899999},2255,9,13,1332,0\n"  # duplicate ts -> keep last
            f"{forming_ts},105,106,104,105,5,{forming_ts + 899999},525,2,3,315,0\n"  # forming -> dropped
        )

        seen_urls: list[str] = []

        def _opener(url: str, timeout=30.0):
            seen_urls.append(url)
            if "2026-11.zip" in url:
                return _Resp(_mk_zip("BTCUSDT-15m-2026-11.csv", monthly_csv))
            if "2026-12-01.zip" in url:
                return _Resp(_mk_zip("BTCUSDT-15m-2026-12-01.csv", daily1_csv))
            if "2026-12-02.zip" in url:
                # 404 skip cleanly
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            raise AssertionError(f"unexpected URL: {url}")

        with tempfile.TemporaryDirectory() as td:
            cdir = Path(td)
            res = CQP.fetch_vision_klines_8col(
                "BTC/USDT:USDT", interval="15m", days=4, cache_dir=cdir, now_ms=cur_ms, opener=_opener
            )
            self.assertEqual(tuple(res.keys()), EM.KLINE_COLS)
            self.assertEqual(res["ts"].dtype, np.int64)
            self.assertEqual(res["ts"].tolist(), [b0, b1])
            self.assertAlmostEqual(float(res["close"][1]), 102.5)
            self.assertAlmostEqual(float(res["qvol"][1]), 2255.0)
            self.assertAlmostEqual(float(res["tbuy"][1]), 13.0)
            # Cache file created with expected key
            cache_file = cdir / "BTCUSDT_15m_2026-11_2026-12-02.npz"
            self.assertTrue(cache_file.is_file())

            # Second call reads from cache without network
            res_cached = CQP.fetch_vision_klines_8col(
                "BTC/USDT:USDT", interval="15m", days=4, cache_dir=cdir, now_ms=cur_ms,
                opener=lambda u, timeout=30.0: (_ for _ in ()).throw(AssertionError("should hit cache")),
            )
            self.assertEqual(res_cached["ts"].tolist(), [b0, b1])

        # Oversize zip entry (> 15_000_000 bytes) must be rejected
        big_buf = io.BytesIO()
        with zipfile.ZipFile(big_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("huge.csv", b"0" * 15_000_001)
        big_bytes = big_buf.getvalue()
        with self.assertRaises(ValueError):
            CQP.fetch_vision_klines_8col(
                "BTC/USDT:USDT", interval="15m", days=2, now_ms=cur_ms,
                opener=lambda u, timeout=30.0: _Resp(big_bytes),
            )

    def test_fetch_public_klines_http_451_fallback(self):
        import urllib.error
        from unittest import mock
        import numpy as np

        now_ms = 1_760_003_600_000

        def _err_451(url, timeout=20.0):
            raise urllib.error.HTTPError(url, 451, "Unavailable For Legal Reasons", {}, None)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "logs").mkdir()
            # Custom opener without allow_vision_fallback -> default False -> raises HTTPError
            with self.assertRaises(urllib.error.HTTPError):
                CQP.fetch_public_klines("BTC/USDT:USDT", interval="15m", days=1, opener=_err_451, root_dir=root, now_ms=now_ms)

            # With allow_vision_fallback=True -> falls back to fetch_vision_klines_8col and returns 6-col DataFrame
            fake_8col = {
                "ts": np.array([now_ms - 1800_000, now_ms - 900_000], dtype=np.int64),
                "open": np.array([100.0, 101.0]),
                "high": np.array([102.0, 103.0]),
                "low": np.array([99.0, 100.0]),
                "close": np.array([101.0, 102.0]),
                "volume": np.array([10.0, 12.0]),
                "qvol": np.array([1010.0, 1224.0]),
                "tbuy": np.array([5.0, 6.0]),
            }
            with mock.patch.object(CQP, "fetch_vision_klines_8col", return_value=fake_8col) as mv:
                df = CQP.fetch_public_klines(
                    "BTC/USDT:USDT", interval="15m", days=1, opener=_err_451,
                    root_dir=root, now_ms=now_ms, allow_vision_fallback=True,
                )
                self.assertEqual(mv.call_count, 1)
                self.assertEqual(list(df.columns), ["ts", "open", "high", "low", "close", "volume"])
                self.assertEqual(len(df), 2)
                self.assertEqual(float(df["close"].iloc[1]), 102.0)

            # Default opener=None -> allow_vision_fallback defaults to True on HTTP 451
            with mock.patch("urllib.request.urlopen", side_effect=_err_451), \
                 mock.patch.object(CQP, "fetch_vision_klines_8col", return_value=fake_8col) as mv2:
                df2 = CQP.fetch_public_klines(
                    "BTC/USDT:USDT", interval="15m", days=1, root_dir=root, now_ms=now_ms,
                )
                self.assertEqual(mv2.call_count, 1)
                self.assertEqual(len(df2), 2)

    def test_fetch_vision_universe_ensures_btc_included(self):
        from unittest import mock
        import numpy as np
        import entry_model as EM

        def _fake(sym, **kw):
            return {
                c: (np.array([1_760_000_400_000], dtype=np.int64) if c == "ts" else np.array([100.0]))
                for c in EM.KLINE_COLS
            }

        with mock.patch.object(CQP, "fetch_vision_klines_8col", side_effect=_fake):
            uni = CQP.fetch_vision_universe(["ETH/USDT:USDT", "SOL/USDT:USDT"], days=5, max_workers=2)
            self.assertIn("BTC/USDT:USDT", uni)
            self.assertIn("ETH/USDT:USDT", uni)
            self.assertIn("SOL/USDT:USDT", uni)

    def test_simulate_testnet_live_ready_zero_lookahead_cap_and_schema(self):
        import numpy as np
        import entry_model as EM

        def _mk_8col(n: int, seed: int, drift: float = 0.0005, *, ts0: int = 1_760_000_400_000) -> dict:
            rng = np.random.default_rng(seed)
            ts = ts0 + np.arange(n, dtype=np.int64) * EM.BAR_MS
            rets = drift + rng.normal(0.0, 0.004, size=n)
            close = 100.0 * np.cumprod(1.0 + rets)
            open_ = np.r_[100.0, close[:-1]]
            spread = np.abs(rng.normal(0.003, 0.0015, size=n))
            high = np.maximum(open_, close) * (1.0 + spread)
            low = np.minimum(open_, close) * (1.0 - spread)
            vol = 1000.0 + rng.uniform(0.0, 500.0, size=n)
            qvol = vol * close
            tbuy = vol * rng.uniform(0.35, 0.65, size=n)
            return {
                "ts": ts, "open": open_, "high": high, "low": low,
                "close": close, "volume": vol, "qvol": qvol, "tbuy": tbuy,
            }

        n_bars = 2600  # ~27 days -> passes EM.FULL_BARS=1500
        syms = ("BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT", "XRP/USDT:USDT", "ADA/USDT:USDT", "DOGE/USDT:USDT")
        base_uni = {s: _mk_8col(n_bars, seed=10 + idx, drift=0.0004 * (1 if idx % 2 == 0 else -1)) for idx, s in enumerate(syms)}

        # Zero-lookahead: mutate bars strictly after t_cut (bar index 2100)
        cut_idx = 2100
        t_cut = int(base_uni["BTC/USDT:USDT"]["ts"][cut_idx])
        mut_uni = {
            s: {col: arr.copy() for col, arr in kd.items()}
            for s, kd in base_uni.items()
        }
        for idx, s in enumerate(syms):
            kd = mut_uni[s]
            slc = slice(cut_idx + 1, n_bars)
            mult = 3.5 if idx % 2 == 0 else 0.25
            for col in ("open", "high", "low", "close"):
                kd[col][slc] *= mult
            kd["volume"][slc] *= 10.0
            kd["qvol"][slc] *= 10.0

        res_base = CQP.simulate_testnet_live_ready(
            base_uni,
            top_pct_grid=(80.0,),  # loose threshold so synthetic data generates trades
            geom_grid=((6.0, 12.0),),
            adx_grid=(15.0,),
            min_alpha=0.01,
            max_positions=2,
            include_trades=True,
        )
        res_mut = CQP.simulate_testnet_live_ready(
            mut_uni,
            top_pct_grid=(80.0,),
            geom_grid=((6.0, 12.0),),
            adx_grid=(15.0,),
            min_alpha=0.01,
            max_positions=2,
            include_trades=True,
        )

        # allow_nan=False check
        raw_json = json.dumps({"schema_ver": CQP.SCHEMA_RESULT, "testnet_live_ready_replay": res_base}, allow_nan=False)
        with tempfile.TemporaryDirectory() as td:
            rp = Path(td) / "replay.json"
            rp.write_text(raw_json, encoding="utf-8")
            val = CQP.validate_import_result(rp)
            self.assertTrue(val["ok"], val["errors"])
            self.assertEqual(val["replay_configs_count"], 1)

        # Closed trades with exit_ts <= t_cut must be identical despite huge future mutations
        tr_base = [t for t in res_base["configs"][0]["trades"] if t["exit_ts"] <= t_cut]
        tr_mut = [t for t in res_mut["configs"][0]["trades"] if t["exit_ts"] <= t_cut]
        self.assertEqual(tr_base, tr_mut)

        # Enforce max_positions concurrency cap across all simulated trades
        all_tr = res_base["configs"][0]["trades"]
        events = []
        for t in all_tr:
            events.append((t["entry_ts"], 1))
            events.append((t["exit_ts"], -1))
        # At scan t, retire exit_ts <= t before opening new -> process -1 before +1 on same timestamp
        events.sort(key=lambda e: (e[0], e[1]))
        cur_open = 0
        max_open = 0
        for _ts, delta in events:
            cur_open += delta
            max_open = max(max_open, cur_open)
        self.assertLessEqual(max_open, 2)

    def test_embed_bundle_in_notebook_self_contained_and_secret_free(self):
        import os

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "logs").mkdir()
            (root / "logs" / "journal.jsonl").write_text("", encoding="utf-8")
            for rel in CQP.BUNDLE_MODULES + CQP.BUNDLE_DATA_FILES:
                dst = root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes((ROOT / rel).read_bytes())
            bpath = root / "logs" / "colab_bundle.zip"
            CQP.export_bundle(bpath, target="testnet", root_dir=root)
            nb_copy = root / "colab_gpu_quant_sweep.ipynb"
            nb_copy.write_bytes((ROOT / "notebooks" / "colab_gpu_quant_sweep.ipynb").read_bytes())

            rep1 = CQP.embed_bundle_in_notebook(bpath, nb_copy)
            rep2 = CQP.embed_bundle_in_notebook(bpath, nb_copy)
            self.assertEqual(rep1["n_cells"], rep2["n_cells"])
            self.assertEqual(rep1["bundle_sha16"], rep2["bundle_sha16"])

            raw_nb = nb_copy.read_text(encoding="utf-8")
            self.assertEqual(CQP.scan_text_for_secrets(raw_nb), [])
            nb = json.loads(raw_nb)
            self.assertEqual(nb.get("nbformat"), 4)
            code_cells = [c for c in nb["cells"] if c.get("cell_type") == "code"]
            for idx, cell in enumerate(code_cells):
                compile("".join(cell.get("source") or []), f"embedded_cell_{idx}", "exec")

            # Simulate clean remote directory with no repo files and run embedded cell
            emb_cell = next(c for c in nb["cells"] if c.get("id") == CQP.EMBEDDED_BUNDLE_TAG)
            with tempfile.TemporaryDirectory() as remote_td:
                remote_dir = Path(remote_td) / "remote_empty"
                remote_dir.mkdir()
                old_cwd = os.getcwd()
                try:
                    os.chdir(remote_dir)
                    ns: dict = {}
                    exec("".join(emb_cell["source"]), ns)
                finally:
                    os.chdir(old_cwd)
                mat_zip = remote_dir / "colab_work" / "colab_bundle.zip"
                self.assertTrue(mat_zip.is_file())
                with zipfile.ZipFile(mat_zip, "r") as zf:
                    names = set(zf.namelist())
                    self.assertIn("entry_model.py", names)
                    self.assertIn("scorecard/entry_scorecard.json", names)
                    self.assertIn("tools/colab_quant_pack.py", names)
                    self.assertIn("tools/atr_quality_probe.py", names)

                # Simulate stale bundle already on Colab -> must overwrite on SHA mismatch
                mat_zip.write_bytes(b"stale-bundle-bytes")
                try:
                    os.chdir(remote_dir)
                    ns2: dict = {}
                    exec("".join(emb_cell["source"]), ns2)
                finally:
                    os.chdir(old_cwd)
                with zipfile.ZipFile(mat_zip, "r") as zf:
                    self.assertIn("tools/atr_quality_probe.py", set(zf.namelist()))

    def test_isolated_subprocess_runs_all_notebook_stages_without_repo_syspath(self):
        import os
        import subprocess

        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "extracted"
            work.mkdir()
            bpath = Path(td) / "colab_bundle.zip"
            CQP.export_bundle(bpath, target="testnet")
            with zipfile.ZipFile(bpath, "r") as zf:
                zf.extractall(work)

            script = r"""
import json, sys, tempfile
from pathlib import Path
import numpy as np
import pandas as pd

work = Path.cwd()
sys.path = [str(work), str(work / "tools")] + [p for p in sys.path if "autonomous-trading-bot" not in p]
import colab_quant_pack as CQP
import entry_model as EM
import journal as J
import monitor_report as MR
import scorecard_train as ST

assert "autonomous-trading-bot" not in Path(CQP.__file__).as_posix()
assert "autonomous-trading-bot" not in Path(J.__file__).as_posix()
assert "autonomous-trading-bot" not in Path(MR.__file__).as_posix()
assert "autonomous-trading-bot" not in Path(ST.__file__).as_posix()
syms_standalone = ST.bot_symbols()
assert isinstance(syms_standalone, list) and len(syms_standalone) == 24 and "BTCUSDT" in syms_standalone
be = CQP.detect_compute_backend()
assert be["backend"]

def mk_df(n, seed, drift=0.0006):
    rng = np.random.default_rng(seed)
    ts0 = 1_760_000_000_000
    rets = drift + rng.normal(0.0, 0.006, size=n)
    c = 100.0 * np.cumprod(1.0 + rets)
    o = np.r_[100.0, c[:-1]]
    h = np.maximum(o, c) * (1.0 + np.abs(rng.normal(0.003, 0.001, size=n)))
    l = np.minimum(o, c) * (1.0 - np.abs(rng.normal(0.003, 0.001, size=n)))
    v = 1000.0 + rng.uniform(0.0, 500.0, size=n)
    return pd.DataFrame({"ts": ts0 + np.arange(n, dtype=np.int64) * 3600_000, "open": o, "high": h, "low": l, "close": c, "volume": v})

# total_bars >= 4000 and >= 4 tasks -> exercises ProcessPoolExecutor(spawn) + initializer
frames = {
    "BTC/USDT:USDT": mk_df(1200, 1),
    "ETH/USDT:USDT": mk_df(1200, 2),
    "SOL/USDT:USDT": mk_df(1200, 3),
    "XRP/USDT:USDT": mk_df(1200, 4),
}
sw = CQP.walk_forward_sweep(
    frames, train_frac=0.70, modes=("baseline",), alpha_grid=(0.05,), score_grid=(0.0,),
    variants={"V0_baseline_1.5_3": {"sl_mult": 1.5, "tp_mult": 3.0, "partial_at_r": 0.0, "partial_pct": 0.5, "be_at_r": 0.0, "trail_atr_mult": 0.0}},
    top_k=1, bootstrap_paths=100, workers=2,
)
assert sw["n_symbols"] == 4 and sw["n_evaluated"] == 1 and len(sw["top_oos"]) == 1

st = CQP.gpu_or_cpu_bootstrap_stress([1.2, -1.0, 0.8, -0.5] * 10, n_paths=100, n_trades=20)
assert st["n_rs"] == 40

trades = json.loads((work / "data" / "testnet_trades.json").read_text(encoding="utf-8"))
lr = CQP.fit_learner_grid_gpu_or_cpu(trades[:120], l2_grid=(0.5,), half_life_grid=(0.0,), r_weight_grid=(False,), iters=40)
assert "passed_gate" in lr

def mk_8col(n, seed):
    rng = np.random.default_rng(seed)
    ts = 1_760_000_400_000 + np.arange(n, dtype=np.int64) * EM.BAR_MS
    rets = 0.0003 + rng.normal(0.0, 0.004, size=n)
    c = 100.0 * np.cumprod(1.0 + rets)
    o = np.r_[100.0, c[:-1]]
    sp = np.abs(rng.normal(0.003, 0.001, size=n))
    v = 1000.0 + rng.uniform(0.0, 500.0, size=n)
    return {"ts": ts, "open": o, "high": np.maximum(o, c) * (1 + sp), "low": np.minimum(o, c) * (1 - sp),
            "close": c, "volume": v, "qvol": v * c, "tbuy": v * rng.uniform(0.4, 0.6, size=n)}

uni = {s: mk_8col(1700, idx + 10) for idx, s in enumerate(("BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT", "XRP/USDT:USDT"))}
rep = CQP.simulate_testnet_live_ready(uni, card_path=work / "scorecard" / "entry_scorecard.json",
                                      top_pct_grid=(80.0,), geom_grid=((6.0, 12.0),), adx_grid=(15.0,), max_positions=2)
assert rep["n_configs"] == 1

out_f = work / "result.json"
out_f.write_text(json.dumps({"schema_ver": CQP.SCHEMA_RESULT, "walk_forward_sweep": sw, "learners": {"testnet": lr}, "testnet_live_ready_replay": rep}, allow_nan=False), encoding="utf-8")
val = CQP.validate_import_result(out_f)
assert val["ok"], val["errors"]
print("ISOLATED_ALL_OK")
"""
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            env["PYTHONPATH"] = os.pathsep.join([str(work), str(work / "tools")])
            proc = subprocess.run(
                [sys.executable, "-c", script],
                cwd=str(work),
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(proc.returncode, 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
            self.assertIn("ISOLATED_ALL_OK", proc.stdout)

    def test_check_bundle_freshness_detects_stale_and_passes_fresh(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "logs").mkdir()
            (root / "logs" / "journal.jsonl").write_text("", encoding="utf-8")
            for rel in CQP.BUNDLE_MODULES + CQP.BUNDLE_DATA_FILES:
                dst = root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes((ROOT / rel).read_bytes())

            bpath = root / "logs" / "colab_bundle.zip"
            nb_copy = root / "colab_gpu_quant_sweep.ipynb"
            nb_copy.write_bytes((ROOT / "notebooks" / "colab_gpu_quant_sweep.ipynb").read_bytes())

            # Before export -> bundle missing -> stale
            f0 = CQP.check_bundle_freshness(bpath, nb_copy, root_dir=root)
            self.assertFalse(f0["bundle_exists"])
            self.assertFalse(f0["bundle_fresh"])
            self.assertFalse(f0["notebook_bundle_fresh"])

            # Export + embed -> both fresh
            CQP.export_bundle(bpath, target="testnet", root_dir=root)
            CQP.embed_bundle_in_notebook(bpath, nb_copy)
            f1 = CQP.check_bundle_freshness(bpath, nb_copy, root_dir=root)
            self.assertTrue(f1["bundle_exists"])
            self.assertTrue(f1["bundle_fresh"])
            self.assertTrue(f1["notebook_bundle_fresh"])
            self.assertEqual(f1["bundle_code_sha256"], f1["expected_code_sha256"])
            self.assertEqual(f1["embedded_sha16"], f1["bundle_sha16"])

            # Mismatch EMBEDDED_BUNDLE_SHA16 -> bundle_fresh=True, notebook_bundle_fresh=False
            nb_obj = json.loads(nb_copy.read_text(encoding="utf-8"))
            emb = next(c for c in nb_obj["cells"] if c.get("id") == CQP.EMBEDDED_BUNDLE_TAG)
            emb["source"] = [ln.replace(f1["embedded_sha16"], "0000000000000000") for ln in emb["source"]]
            nb_copy.write_text(json.dumps(nb_obj), encoding="utf-8")
            f2 = CQP.check_bundle_freshness(bpath, nb_copy, root_dir=root)
            self.assertTrue(f2["bundle_fresh"])
            self.assertFalse(f2["notebook_bundle_fresh"])

            # Modify a bundled module -> code_sha256 stale
            (root / "journal.py").write_text("# modified\n", encoding="utf-8")
            f3 = CQP.check_bundle_freshness(bpath, nb_copy, root_dir=root)
            self.assertFalse(f3["bundle_fresh"])
            self.assertFalse(f3["notebook_bundle_fresh"])

    def test_replay_partial_pct_and_min_tp_pct_fidelity(self):
        import numpy as np
        import entry_model as EM

        # Craft deterministic bar sequence: sig_idx=0, entry=open[1]=100.0, atr=0.01 (sl_mult=1 -> dist=0.01, tp_mult=2 -> 0.02 < min_tp_pct*100=0.4)
        ts = np.array([0, 900_000, 1_800_000, 2_700_000, 3_600_000], dtype=np.int64)
        op = np.array([100.0, 100.0, 100.0, 100.0, 100.0])
        hi = np.array([100.0, 100.10, 100.05, 100.50, 100.50])
        lo = np.array([100.0, 99.995, 100.005, 100.005, 100.005])
        cl = np.array([100.0, 100.05, 100.02, 100.40, 100.40])
        # Bar 1: hit +1R (100.01) -> partial_done, SL -> 100.00. Does NOT hit min_tp_pct=0.004 (100.40) on bar 1 (hi=100.10).
        # Bar 3: hi=100.50 >= 100.40 -> TP at 100.40 (40R!)
        out_30 = CQP._simulate_trade_outcome(
            op, hi, lo, cl, ts, 0, "LONG", 0.01,
            sl_mult=1.0, tp_mult=2.0, fee_rate=0.0, slip_rate=0.0,
            be_offset=0.0, max_hold_bars=10, partial_pct=0.3, min_tp_pct=0.004,
        )
        self.assertIsNotNone(out_30)
        self.assertEqual(out_30["exit_reason"], "TP")
        self.assertEqual(out_30["exit_ts"], int(ts[3]))
        # 0.3 * 1.0 + 0.7 * 40.0 = 28.3
        self.assertAlmostEqual(out_30["net_r"], 0.3 * 1.0 + 0.7 * 40.0, places=6)

        # Without min_tp_pct floor (0.0), TP=100.02 is hit on bar 1 (2R)
        out_floor0 = CQP._simulate_trade_outcome(
            op, hi, lo, cl, ts, 0, "LONG", 0.01,
            sl_mult=1.0, tp_mult=2.0, fee_rate=0.0, slip_rate=0.0,
            be_offset=0.0, max_hold_bars=10, partial_pct=0.3, min_tp_pct=0.0,
        )
        self.assertEqual(out_floor0["exit_ts"], int(ts[1]))
        self.assertAlmostEqual(out_floor0["net_r"], 0.3 * 1.0 + 0.7 * 2.0, places=6)

        # With partial_pct=0.5 -> 0.5 * 1.0 + 0.5 * 40.0 = 20.5
        out_50 = CQP._simulate_trade_outcome(
            op, hi, lo, cl, ts, 0, "LONG", 0.01,
            sl_mult=1.0, tp_mult=2.0, fee_rate=0.0, slip_rate=0.0,
            be_offset=0.0, max_hold_bars=10, partial_pct=0.5, min_tp_pct=0.004,
        )
        self.assertAlmostEqual(out_50["net_r"], 0.5 * 1.0 + 0.5 * 40.0, places=6)

        # simulate_testnet_live_ready records partial_pct=0.3 (from card) and min_tp_pct=0.004
        n_bars = 1700
        rng = np.random.default_rng(21)
        ts_u = 1_760_000_400_000 + np.arange(n_bars, dtype=np.int64) * EM.BAR_MS
        c_u = 100.0 * np.cumprod(1.0 + 0.0002 + rng.normal(0.0, 0.003, size=n_bars))
        o_u = np.r_[100.0, c_u[:-1]]
        sp = np.abs(rng.normal(0.002, 0.001, size=n_bars))
        v_u = 1000.0 + rng.uniform(0.0, 200.0, size=n_bars)
        uni = {
            s: {
                "ts": ts_u, "open": o_u, "high": np.maximum(o_u, c_u) * (1 + sp),
                "low": np.minimum(o_u, c_u) * (1 - sp), "close": c_u,
                "volume": v_u, "qvol": v_u * c_u, "tbuy": v_u * 0.5,
            }
            for s in ("BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT", "XRP/USDT:USDT")
        }
        rep = CQP.simulate_testnet_live_ready(
            uni, top_pct_grid=(80.0,), geom_grid=((6.0, 12.0),), adx_grid=(15.0,), max_positions=2
        )
        self.assertAlmostEqual(rep["params"]["partial_pct"], 0.3, places=6)
        self.assertAlmostEqual(rep["params"]["min_tp_pct"], 0.004, places=6)

    def test_run_notebook_headless_populates_outputs_and_preserves_freshness(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            nb_path = root / "mini.ipynb"
            wroot = root / "runner"
            cdir = root / "kline_cache"
            cdir.mkdir()
            (cdir / "sample.npz").write_bytes(b"npz-cache-test")

            src1 = [
                "from pathlib import Path\n",
                "x = 21 * 2\n",
                "print('cwd=', Path.cwd())\n",
                f"print('root=', {str(ROOT)!r})\n",
            ]
            src2 = [
                "import json\n",
                "print('x_next=', x + 1)\n",
                "out = Path.cwd() / 'colab_work' / 'colab_result.json'\n",
                "out.parent.mkdir(parents=True, exist_ok=True)\n",
                "out.write_text(json.dumps({'ok': True}), encoding='utf-8')\n",
            ]
            nb_orig = {
                "nbformat": 4,
                "nbformat_minor": 5,
                "metadata": {},
                "cells": [
                    {"cell_type": "markdown", "id": "md1", "metadata": {}, "source": ["# Header\n"]},
                    {"cell_type": "code", "id": "c1", "execution_count": None, "metadata": {}, "outputs": [], "source": src1},
                    {"cell_type": "code", "id": "c2", "execution_count": None, "metadata": {}, "outputs": [], "source": src2},
                ],
            }
            nb_path.write_text(json.dumps(nb_orig, indent=1), encoding="utf-8")

            res_out = root / "out_result.json"
            rep_out = root / "out_replay.json"
            rep = CQP.run_notebook_headless(
                nb_path,
                work_root=wroot,
                cache_dir=cdir,
                write_outputs=True,
                result_out=res_out,
                replay_out=rep_out,
            )
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["cells_executed"], 2)
            self.assertTrue(rep["outputs_written"])
            self.assertEqual(rep["result_out"], str(res_out))
            self.assertIsNone(rep["replay_out"])
            self.assertTrue(res_out.is_file())
            self.assertTrue((wroot / "colab_work" / "kline_cache" / "sample.npz").is_file())

            nb_after_raw = nb_path.read_text(encoding="utf-8")
            self.assertEqual(CQP.scan_text_for_secrets(nb_after_raw), [])
            nb_after = json.loads(nb_after_raw)
            code_cells = [c for c in nb_after["cells"] if c.get("cell_type") == "code"]
            self.assertEqual(len(code_cells), 2)
            self.assertEqual(code_cells[0]["execution_count"], 1)
            self.assertEqual(code_cells[1]["execution_count"], 2)
            self.assertEqual(code_cells[0]["source"], src1)
            self.assertEqual(code_cells[1]["source"], src2)
            self.assertEqual(code_cells[0]["outputs"][0]["output_type"], "stream")
            self.assertEqual(code_cells[0]["outputs"][0]["name"], "stdout")
            out0_txt = "".join(code_cells[0]["outputs"][0]["text"])
            self.assertIn("<WORK>", out0_txt)
            self.assertNotIn(str(wroot), out0_txt)
            self.assertNotIn(str(ROOT), out0_txt)
            self.assertNotIn(str(ROOT).replace("\\", "/"), out0_txt)
            out1_txt = "".join(code_cells[1]["outputs"][0]["text"])
            self.assertIn("x_next= 43", out1_txt)


if __name__ == "__main__":
    unittest.main()
