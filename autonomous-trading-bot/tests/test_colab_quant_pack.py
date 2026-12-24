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
            for rel in CQP.BUNDLE_MODULES:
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


if __name__ == "__main__":
    unittest.main()
