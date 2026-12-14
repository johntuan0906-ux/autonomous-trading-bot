# -*- coding: utf-8 -*-
"""(01/11) B-034: `learner.json` phai GIU khoa LA (khoi `refit`) khi bot hoc online.

Do that: sau khi `tools/learner_refit.py --write` ghi model DA KIEM DINH holdout, chi vai gio
sau TESTNET co `n=736`, `w≠0` nhung **`refit: null`** — vi `OnlineLearner.save()` ghi lai
dung `w/b/n/ts`. Mat dau vet ⇒ khong con cach biet model dang chay co phai model da kiem dinh
⇒ moi ket luan ve learner deu khong co nguon goc.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import learner as L        # noqa: E402

REFIT = {"neutral": False, "holdout": 0.2, "logloss_model": 0.6885,
         "logloss_base": 0.6940, "target": "testnet"}


class TestGiuKhoaLa(unittest.TestCase):
    def _f(self, tmp: str) -> Path:
        return Path(tmp) / "learner.json"

    def test_hoc_online_KHONG_xoa_khoi_refit(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._f(d)
            p.write_text(json.dumps({"w": {}, "b": 0.5, "n": 10, "ts": 1.0, "refit": REFIT}),
                         encoding="utf-8")
            lr = L.OnlineLearner(path=str(p))
            self.assertEqual(lr._extra.get("refit"), REFIT, "phai doc duoc khoi refit")
            lr.update({f: 0.0 for f in L.FEATURES}, "LONG", True)
            saved = json.loads(p.read_text(encoding="utf-8"))
            self.assertIn("refit", saved, "B-034: hoc online KHONG duoc xoa khoi refit")
            self.assertEqual(saved["refit"]["logloss_model"], 0.6885)
            self.assertEqual(saved["n"], 11, "van phai ghi n binh thuong")

    def test_learner_moi_thi_khong_co_khoa_la(self):
        with tempfile.TemporaryDirectory() as d:
            lr = L.OnlineLearner(path=str(self._f(d)))
            self.assertEqual(lr._extra, {})
            lr.update({f: 0.0 for f in L.FEATURES}, "SHORT", False)
            saved = json.loads(self._f(d).read_text(encoding="utf-8"))
            self.assertEqual(sorted(saved.keys()), ["b", "n", "ts", "w"])


class TestPhatHienTrongSoTroi(unittest.TestCase):
    """(B-080) `refit_drift()` — khoi `refit` co the noi ve model TU LUC REFIT, khong phai
    model dang chay. Do that LIVE 07/12/2026: `refit.neutral=true` (⇒ w phai = 0) nhung
    thuc te 16/20 trong so ≠ 0, `b=0.6328`, `n=458`, lan hoc cuoi 30/11.
    """

    def _f(self, tmp: str) -> Path:
        return Path(tmp) / "learner.json"

    def _load(self, d: str, rec: dict) -> L.OnlineLearner:
        p = self._f(d)
        p.write_text(json.dumps(rec), encoding="utf-8")
        return L.OnlineLearner(path=str(p))

    def test_khong_co_refit_thi_bao_chua_kiem_dinh(self):
        with tempfile.TemporaryDirectory() as d:
            lr = self._load(d, {"w": {k: 0.3 for k in L.FEATURES}, "b": 0.4, "n": 50, "ts": 1.0})
            dr = lr.refit_drift()
            self.assertFalse(dr["known"])
            self.assertTrue(dr["warn"], "khong duoc im lang khi model chua co bang chung")
            self.assertIn("kiem dinh", dr["warn"])

    def test_trung_tinh_that_khong_bao(self):
        with tempfile.TemporaryDirectory() as d:
            lr = self._load(d, {"w": {k: 0.0 for k in L.FEATURES}, "b": 0.59, "n": 851,
                                "ts": 1.0,
                                "refit": {"neutral": True, "w_norm": 0.0, "n_at_refit": 851}})
            dr = lr.refit_drift()
            self.assertTrue(dr["known"])
            self.assertFalse(dr["drifted"], dr)
            self.assertEqual(dr["warn"], "")
            self.assertEqual(dr["n_since"], 0)

    def test_bao_khi_SGD_dung_lai_model_sau_refit_trung_tinh(self):
        with tempfile.TemporaryDirectory() as d:
            lr = self._load(d, {"w": {k: 0.1 for k in L.FEATURES}, "b": 0.63, "n": 458,
                                "ts": 1.0,
                                "refit": {"neutral": True, "w_norm": 0.0, "n_at_refit": 400}})
            dr = lr.refit_drift()
            self.assertTrue(dr["drifted"], "||w||=%.3f vuot floor trong khi refit noi trung tinh"
                            % dr["w_norm_now"])
            self.assertIn("troi khoi moc refit", dr["warn"])
            self.assertEqual(dr["n_since"], 58)

    def test_file_cu_khong_co_moc_w_norm_van_bat_duoc_bang_neutral(self):
        """LIVE 07/12/2026: chi co `neutral`, khong co `w_norm`/`n_at_refit` (refit truoc B-080)."""
        with tempfile.TemporaryDirectory() as d:
            lr = self._load(d, {"w": {k: 0.2 for k in L.FEATURES}, "b": 0.6328, "n": 458,
                                "ts": 1.0,
                                "refit": {"neutral": True, "holdout": 0.2,
                                          "logloss_model": 0.6696, "logloss_base": 0.6546}})
            dr = lr.refit_drift()
            self.assertIsNone(dr["w_norm_refit"])
            self.assertTrue(dr["drifted"])
            self.assertIn("CONG BO trung tinh", dr["warn"])

    def test_model_thang_doi_chut_it_khong_bao(self):
        with tempfile.TemporaryDirectory() as d:
            lr = self._load(d, {"w": {k: 0.12 for k in L.FEATURES}, "b": 0.4, "n": 900, "ts": 1.0,
                                "refit": {"neutral": False, "w_norm": 0.5367,
                                          "n_at_refit": 851}})
            dr = lr.refit_drift()
            self.assertGreater(dr["w_norm_now"], 0.5)
            self.assertFalse(dr["drifted"], dr)
            self.assertEqual(dr["warn"], "")

    def test_hoc_online_khong_lam_mat_moc_w_norm(self):
        """B-034 + B-080: `save()` phai giu CA moc `w_norm` lan `n_at_refit`."""
        with tempfile.TemporaryDirectory() as d:
            lr = self._load(d, {"w": {k: 0.0 for k in L.FEATURES}, "b": 0.59, "n": 851, "ts": 1.0,
                                "refit": {"neutral": True, "w_norm": 0.0, "n_at_refit": 851,
                                          "excluded_reasons": ["FLATTEN"]}})
            for _ in range(40):
                lr.update({f: 0.9 for f in L.FEATURES}, "LONG", True)
            saved = json.loads(self._f(d).read_text(encoding="utf-8"))
            self.assertEqual(saved["refit"]["w_norm"], 0.0)
            self.assertEqual(saved["refit"]["n_at_refit"], 851)
            self.assertEqual(saved["refit"]["excluded_reasons"], ["FLATTEN"])
            dr = lr.refit_drift()
            self.assertTrue(dr["drifted"], "40 lan hoc du keo ||w|| vuot floor ⇒ phai bao")
            self.assertEqual(dr["n_since"], 40)

    def test_khong_no_khi_du_lieu_rac(self):
        with tempfile.TemporaryDirectory() as d:
            lr = self._load(d, {"w": {}, "b": 0.0, "n": 0, "ts": 0.0, "refit": "khong phai dict"})
            dr = lr.refit_drift()
            self.assertFalse(dr["known"])
            self.assertIsInstance(dr["warn"], str)
