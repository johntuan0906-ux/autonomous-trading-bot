# -*- coding: utf-8 -*-
"""Test `tools/learner_refit.py` — dựng lại learner bằng FIT OFFLINE + kiểm định holdout.

Vì sao (28/10, hội đồng 4 ALLOW / 0 VETO): learner online (SGD) **đúng công thức** nhưng chạy trên
chuỗi KHÔNG DỪNG ⇒ trọng số bị chi phối bởi ~100 lệnh gần nhất. Đo thật: TESTNET **WIN thực tế 58%
nhưng learner dự đoán p=23%** (edge −0.53) ⇒ chặn 64% setup ⇒ `BLOCKED_LEARN` ⇒ bot đứng yên.
Nguyên tắc bắt buộc: **model dùng để chặn tiền thật thì phải kiểm định được**, và phải có **lưới an
toàn**: không chứng minh được edge ⇒ **TRUNG TÍNH** (không chặn ai).
"""
from __future__ import annotations

import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import learner as L          # noqa: E402
import learner_refit as LR   # noqa: E402


def _mk(tmp: Path, n=200, *, signal=True, seed=7) -> Path:
    """Tạo journal giả: feats có/không có tín hiệu ⇒ nhãn theo TIỀN (pnl > 0)."""
    import random
    rnd = random.Random(seed)
    lines = []
    for i in range(n):
        x = rnd.uniform(0, 1)
        feats = {k: rnd.uniform(-0.5, 0.5) for k in L.FEATURES}
        feats["tech"] = x
        p_win = (0.2 + 0.7 * x) if signal else 0.5
        won = rnd.random() < p_win
        lines.append(json.dumps({"ts": float(i), "event": "OPEN", "pair": "P%d/USDT:USDT" % i,
                                 "direction": "LONG", "feats": feats}))
        lines.append(json.dumps({"ts": float(i) + 0.5, "event": "CLOSE",
                                 "pair": "P%d/USDT:USDT" % i, "direction": "LONG",
                                 "pnl": 1.0 if won else -1.0, "won": won, "r": 1.0 if won else -1.0}))
    d = tmp / "logs"
    d.mkdir(parents=True, exist_ok=True)
    (d / "journal.jsonl").write_text("\n".join(lines), encoding="utf-8")
    return tmp


class TestCoBan(unittest.TestCase):
    def test_logit_va_sigmoid(self):
        self.assertAlmostEqual(LR.sigmoid(LR.logit(0.7)), 0.7, places=6)
        self.assertAlmostEqual(LR.sigmoid(0.0), 0.5)

    def test_vector_dao_dau_cho_SHORT(self):
        f = {"tech": 1.0, "sent": -2.0}
        self.assertAlmostEqual(LR.vector(f, "LONG")["tech"], 1.0)
        self.assertAlmostEqual(LR.vector(f, "SHORT")["tech"], -1.0)
        self.assertAlmostEqual(LR.vector(f, "SHORT")["sent"], 2.0)

    def test_edge_giong_learner(self):
        feats = {k: 0.5 for k in L.FEATURES}
        w = {k: 0.0 for k in L.FEATURES}
        self.assertAlmostEqual(LR.edge_of(feats, w, 0.0), 0.0)
        self.assertGreater(LR.edge_of(feats, w, 2.0), 0.7)     # sigmoid(2)=0.88 ⇒ edge 0.76
        self.assertLess(LR.edge_of(feats, w, -2.0), -0.7)

    def test_logloss_base_rate_bang_cong_thuc(self):
        rows = [({k: 0.0 for k in L.FEATURES}, 1.0)] * 7 + \
               [({k: 0.0 for k in L.FEATURES}, 0.0)] * 3
        p = 0.7
        want = -(p * math.log(p) + (1 - p) * math.log(1 - p))
        self.assertAlmostEqual(LR.logloss(rows, {}, LR.logit(p)), want, places=6)


class TestFitVaKiemDinh(unittest.TestCase):
    def test_fit_hoc_duoc_tin_hieu(self):
        rows = [({"tech": 1.0}, 1.0)] * 30 + [({"tech": 0.0}, 0.0)] * 30
        m = LR.fit(rows, iters=300)
        self.assertGreater(m["w"]["tech"], 0.0, "phai hoc ra tech lien quan THANG")

    def test_co_tin_hieu_thi_KHONG_trung_tinh(self):
        with tempfile.TemporaryDirectory() as t:
            base = _mk(Path(t), n=300, signal=True)
            r = LR.refit_one("T", base, holdout=0.25, iters=400)
            self.assertFalse(r["neutral"], r.get("reason"))
            self.assertLess(r["logloss_model"], r["logloss_base"])
            self.assertGreater(r["edge_median_test"], 0.0, "co tin hieu ⇒ edge duong")

    def test_khong_tin_hieu_thi_TRUNG_TINH_va_khong_chan(self):
        with tempfile.TemporaryDirectory() as t:
            base = _mk(Path(t), n=300, signal=False, seed=11)
            r = LR.refit_one("T", base, holdout=0.25, iters=400)
            self.assertTrue(r["neutral"], "khong thang base-rate ⇒ phai TRUNG TINH")
            self.assertEqual(r["blocked_pct_test"], 0.0, "trung tinh ⇒ khong chan gi")

    def test_qua_it_lenh_thi_khong_fit(self):
        with tempfile.TemporaryDirectory() as t:
            base = _mk(Path(t), n=20)
            r = LR.refit_one("T", base, min_train=80)
            self.assertTrue(r["neutral"])
            self.assertIn("KHONG fit", r["reason"])

    def test_write_ghi_file_dung_dang_va_co_backup(self):
        with tempfile.TemporaryDirectory() as t:
            base = _mk(Path(t), n=300, signal=False, seed=3)
            lp = base / "logs" / "learner.json"
            lp.write_text(json.dumps({"w": {k: 9.0 for k in L.FEATURES}, "b": 9.0, "n": 1}),
                          encoding="utf-8")
            r = LR.refit_one("T", base, holdout=0.25, iters=200, write=True)
            self.assertTrue(Path(r["written"]).exists())
            self.assertTrue(Path(str(lp) + ".bak-refit").exists(), "phai backup truoc khi ghi")
            data = json.loads(lp.read_text(encoding="utf-8"))
            self.assertTrue(data["refit"]["neutral"])
            self.assertEqual(set(data["w"]), set(L.FEATURES))
            self.assertAlmostEqual(data["w"]["tech"], 0.0, places=6)
            # learner that doc lai duoc; TRUNG TINH ⇒ khong chan setup nao (bat ke base-rate)
            obj = L.OnlineLearner(path=str(lp))
            for x in (-1.0, 0.0, 1.0):
                self.assertGreater(obj.edge({k: x for k in L.FEATURES}, "LONG"),
                                   LR.LEARN_MIN_EDGE,
                                   "trung tinh khong duoc chan o bat ky bo feats nao")

    def test_khong_co_journal_thi_khong_no(self):
        with tempfile.TemporaryDirectory() as t:
            r = LR.refit_one("T", Path(t))
            self.assertEqual(r["n"], 0)
            self.assertTrue(r["neutral"])

    def test_walk_forward_da_luong_loc_nhieu_chon_dung_feature(self):
        with tempfile.TemporaryDirectory() as t:
            base = _mk(Path(t), n=300, signal=True, seed=42)
            prs = LR.load_pairs(base / "logs" / "journal.jsonl")
            rows = [(LR.vector(f, d), 1.0 if pnl > 0 else 0.0) for f, d, pnl in prs]
            ranked = LR.rank_features(rows[:200])
            self.assertEqual(ranked[0], "tech", "tech co tin hieu phai xep dau")
            m = LR.tune_walk_forward(rows[:220], iters=200, workers=4)
            self.assertIn("tech", m["active_features"])
            self.assertGreater(m["w"]["tech"], 0.0)



class TestLoaiExitBiEpBuoc(unittest.TestCase):
    """(B-079) Exit do kill-switch (`FLATTEN`) khong phai ket qua cua setup ⇒ pha tap train.

    Do that 07/12/2026 tren journal TESTNET: `FLATTEN` = 2352/3597 ban ghi CLOSE, WR 45%,
    tong pnl -1077 USDT. `learner_refit` dan nhan theo TIEN (`pnl>0`) nen nhung lenh bi ep
    dong day vao train = day learner hoc "cach bot dung", khong hoc "setup nao tot".
    """

    def _mk_mixed(self, tmp: Path, *, n_nat=260, n_flat=140, seed=5) -> Path:
        """OPEN co `tech` mang tin hieu (exit TU NHIENTP/SL) + FLATTEN chong lai tin hieu."""
        import random
        rnd = random.Random(seed)
        lines = []
        i = 0

        def emit(feats, won, reason, pnl):
            nonlocal i
            lines.append(json.dumps({"ts": float(i), "event": "OPEN",
                                     "pair": "M%d/USDT:USDT" % i, "direction": "LONG",
                                     "feats": feats}))
            lines.append(json.dumps({"ts": float(i) + 0.5, "event": "CLOSE",
                                     "pair": "M%d/USDT:USDT" % i, "direction": "LONG",
                                     "pnl": pnl, "won": won, "r": pnl, "reason": reason}))
            i += 1

        for _ in range(n_nat):
            x = rnd.uniform(0, 1)
            feats = {k: rnd.uniform(-0.5, 0.5) for k in L.FEATURES}
            feats["tech"] = x
            won = rnd.random() < (0.15 + 0.75 * x)
            emit(feats, won, "TP" if won else "SL", 1.0 if won else -1.0)
        for j in range(n_flat):
            feats = {k: rnd.uniform(-0.5, 0.5) for k in L.FEATURES}
            feats["tech"] = 1.0                     # tech CAO NHAT nhung van bi ep dong
            emit(feats, False, ("FLATTEN", "NO_SL")[j % 2], -1.0)      # (B-120) ca hai deu bi ep
        d = tmp / "logs"
        d.mkdir(parents=True, exist_ok=True)
        (d / "journal.jsonl").write_text("\n".join(lines), encoding="utf-8")
        return tmp

    def test_mac_dinh_loai_FLATTEN_va_dem_du_cong_bang(self):
        with tempfile.TemporaryDirectory() as t:
            base = self._mk_mixed(Path(t))
            jp = base / "logs" / "journal.jsonl"
            st_keep, st_drop = {}, {}
            all_p = LR.load_pairs(jp, exclude_reasons=(), stats=st_keep)
            nat_p = LR.load_pairs(jp, stats=st_drop)
            self.assertEqual(len(all_p), 400)
            self.assertEqual(len(nat_p), 260, "phai con dung so lenh exit tu nhien")
            self.assertEqual(st_drop["excluded"], 140)
            self.assertEqual(st_keep["excluded"], 0)

    def test_FLATTEN_che_tin_hieu_va_loai_ra_thi_hoc_lai_duoc(self):
        with tempfile.TemporaryDirectory() as t:
            jp = self._mk_mixed(Path(t)) / "logs" / "journal.jsonl"

            def wtech(**kw):
                prs = LR.load_pairs(jp, **kw)
                rows = [(LR.vector(f, d), 1.0 if pnl > 0 else 0.0) for f, d, pnl in prs]
                return LR.fit(rows, iters=400)["w"]["tech"]

            keep, drop = wtech(exclude_reasons=()), wtech()
            self.assertGreater(drop, 0.1, "exit tu nhien ⇒ phai hoc ra tech duong")
            self.assertLess(keep, drop, "FLATTEN keo weight tech xuong (che tin hieu)")

    def test_refit_one_bao_cao_n_excluded(self):
        with tempfile.TemporaryDirectory() as t:
            base = self._mk_mixed(Path(t))
            r = LR.refit_one("T", base, holdout=0.25, iters=300)
            self.assertEqual(r["n_excluded"], 140, r)
            self.assertEqual(r["excluded_reasons"], ["FLATTEN", "NO_SL"])
            self.assertEqual(r["n"] + r["n_excluded"], 400)

    def test_exclude_reasons_rong_tai_lap_duoc_du_lieu_cu(self):
        with tempfile.TemporaryDirectory() as t:
            base = self._mk_mixed(Path(t))
            r = LR.refit_one("T", base, holdout=0.25, iters=300, exclude_reasons=())
            self.assertEqual(r["n"], 400)
            self.assertEqual(r["n_excluded"], 0)
            self.assertEqual(r["excluded_reasons"], [])

    def test_write_luu_moc_w_norm_va_n_at_refit(self):
        """(B-080) bang chung holdout phai kem MOC de biet trong so da troi chua."""
        with tempfile.TemporaryDirectory() as t:
            base = _mk(Path(t), n=300, signal=True)
            lp = base / "logs" / "learner.json"
            r = LR.refit_one("T", base, holdout=0.25, iters=300, write=True)
            ref = json.loads(lp.read_text(encoding="utf-8"))["refit"]
            self.assertIn("w_norm", ref)
            self.assertEqual(ref["n_at_refit"], r["n_train"])
            self.assertEqual(ref["excluded_reasons"], ["FLATTEN", "NO_SL"])
            if r["neutral"]:
                self.assertAlmostEqual(ref["w_norm"], 0.0, places=6)
            else:
                self.assertGreater(ref["w_norm"], 0.0)


class TestBackupKhongBiGhiDe(unittest.TestCase):
    """(B-081) `--write` nhieu lan KHONG duoc xoa duong lui cua lan dau tien.

    Do that 07/12/2026: backup ghi vao CUNG mot ten `learner.json.bak-refit` ⇒ lan write thu
    hai ghi de lan thu nhat, mat han ban chua trong so drift (b=0.4182/n=799) da sinh 1897
    `BLOCKED_LEARN` tren TESTNET ⇒ khong do duoc phan chung gate chan dung hay chan sai.
    """

    def _lp(self, base: Path, b: float = 1.0) -> Path:
        lp = base / "logs" / "learner.json"
        lp.write_text(json.dumps({"w": {k: 0.4 for k in L.FEATURES}, "b": b, "n": 100,
                                  "ts": 1.0}), encoding="utf-8")
        return lp

    def _timed(self, lp: Path) -> list:
        return sorted(Path(lp).parent.glob(Path(lp).name + ".bak-refit-[0-9]*"),
                      key=lambda p: p.name)

    def test_hai_lan_write_giu_du_cac_moc(self):
        with tempfile.TemporaryDirectory() as t:
            base = _mk(Path(t), n=300, signal=False, seed=3)
            lp = self._lp(base, b=1.0)
            r1 = LR.refit_one("T", base, holdout=0.25, iters=200, write=True)
            first = r1["backup"]["timed"]
            self.assertTrue(Path(first).exists())
            self.assertEqual(json.loads(Path(first).read_text(encoding="utf-8"))["b"], 1.0,
                             "moc lan mot phai la learner TRUOC khi ghi")
            self._lp(base, b=2.5)                   # gia lap bot da hoc lai gi hai lan write
            r2 = LR.refit_one("T", base, holdout=0.25, iters=200, write=True)
            self.assertNotEqual(r2["backup"]["timed"], first, "khong duoc de-trung ten backup")
            self.assertTrue(Path(first).exists(), "B-081: moc lan mot van con sau lan write 2")
            self.assertEqual(json.loads(Path(first).read_text(encoding="utf-8"))["b"], 1.0)
            self.assertEqual(json.loads(
                Path(r2["backup"]["timed"]).read_text(encoding="utf-8"))["b"], 2.5)
            self.assertEqual(len(self._timed(lp)), 2)

    def test_legacy_bak_refit_khong_bi_ghi_de(self):
        with tempfile.TemporaryDirectory() as t:
            base = _mk(Path(t), n=300, signal=False, seed=3)
            lp = self._lp(base, b=1.0)
            r = LR.refit_one("T", base, holdout=0.25, iters=200, write=True)
            self.assertEqual(r["backup"]["legacy_created"], str(lp) + ".bak-refit")
            self.assertEqual(json.loads(
                Path(str(lp) + ".bak-refit").read_text(encoding="utf-8"))["b"], 1.0)
            self._lp(base, b=7.7)
            r2 = LR.refit_one("T", base, holdout=0.25, iters=200, write=True)
            self.assertEqual(json.loads(
                Path(str(lp) + ".bak-refit").read_text(encoding="utf-8"))["b"], 1.0,
                "'.bak-refit' la duong lui DAU TIEN, khong phai noi ghi de lap lai")
            self.assertIsNone(r2["backup"]["legacy_created"],
                              "lan 2 khong tao lai '.bak-refit'")

    def test_keep_backups_don_dung_so_ban(self):
        with tempfile.TemporaryDirectory() as t:
            base = _mk(Path(t), n=300, signal=False, seed=3)
            lp = self._lp(base, b=1.0)
            for b in (1.0, 2.0, 3.0, 4.0, 5.0, 6.0):
                self._lp(base, b=b)
                LR.backup_learner(lp, keep=2)
            left = self._timed(lp)
            self.assertEqual(len(left), 2, [p.name for p in left])
            self.assertEqual(json.loads(
                Path(str(lp) + ".bak-refit").read_text(encoding="utf-8"))["b"], 1.0,
                "keep chi don ban timestamp, khong dong vao '.bak-refit'")
            for b in (8.0, 9.0):
                self._lp(base, b=b)
                LR.backup_learner(lp, keep=0)       # 0 = giu het
            self.assertGreaterEqual(len(self._timed(lp)), 4)

    def test_khong_co_learner_cu_thi_khong_co_backup(self):
        with tempfile.TemporaryDirectory() as t:
            base = _mk(Path(t), n=300, signal=False, seed=3)
            (base / "logs" / "learner.json").unlink(missing_ok=True)
            r = LR.refit_one("T", base, holdout=0.25, iters=200, write=True)
            self.assertIsNone(r["backup"], "khong co file cu ⇒ khong co gi de backup")
            self.assertTrue(Path(r["written"]).exists())


class TestTimeDecayVaRWeight(unittest.TestCase):
    """Kiem tra `pair_trades_rich`, `sample_weights`, causal `ref_ts`, weighted fit/tune va avgR."""

    def test_pair_trades_rich_va_tuong_thich_nguoc(self):
        with tempfile.TemporaryDirectory() as t:
            base = _mk(Path(t), n=12, signal=True, seed=9)
            jp = base / "logs" / "journal.jsonl"
            rich = LR.pair_trades_rich(jp)
            legacy_load = LR.load_pairs(jp)
            legacy_pair = LR.pair_trades(jp)
            self.assertEqual(len(rich), 12)
            self.assertEqual(legacy_load, legacy_pair)
            self.assertEqual(len(legacy_load), len(rich))
            for r_item, (f, d, pnl) in zip(rich, legacy_load):
                self.assertEqual(r_item["feats"], f)
                self.assertEqual(r_item["direction"], d)
                self.assertAlmostEqual(r_item["pnl"], pnl)
                self.assertIn("exit_ts", r_item)
                self.assertIn("r_mult", r_item)
                self.assertGreater(r_item["exit_ts"], 0.0)
                self.assertIn(r_item["r_mult"], (-1.0, 1.0))

    def test_sample_weights_time_decay_va_causal_ref_ts(self):
        day = 86400.0
        samples = [
            {"exit_ts": 10.0 * day, "r_mult": 1.0},
            {"exit_ts": 17.0 * day, "r_mult": 1.0},
            {"exit_ts": 24.0 * day, "r_mult": 1.0},
        ]
        # mac dinh tat => 1.0 het
        self.assertEqual(LR.sample_weights(samples), [1.0, 1.0, 1.0])
        # ref_ts=None => lay max(exit_ts) = 24*day (khong nhin tuong lai)
        w = LR.sample_weights(samples, half_life_days=7.0)
        self.assertAlmostEqual(w[0], 0.25, places=6)
        self.assertAlmostEqual(w[1], 0.5, places=6)
        self.assertAlmostEqual(w[2], 1.0, places=6)
        # ref_ts truyen tuong minh nho hon exit_ts cuoi -> age bi clamp ve 0 => 1.0
        w_causal = LR.sample_weights(samples, half_life_days=7.0, ref_ts=17.0 * day)
        self.assertAlmostEqual(w_causal[0], 0.5, places=6)
        self.assertAlmostEqual(w_causal[1], 1.0, places=6)
        self.assertAlmostEqual(w_causal[2], 1.0, places=6)

    def test_sample_weights_r_weight_duong_an_toan(self):
        samples = [
            {"exit_ts": 100.0, "r_mult": 0.0},
            {"exit_ts": 100.0, "r_mult": -1.0},
            {"exit_ts": 100.0, "r_mult": 2.5},
            {"exit_ts": 100.0, "r_mult": 150.0},
        ]
        w = LR.sample_weights(samples, r_weight=True)
        self.assertTrue(all(x > 0.0 and math.isfinite(x) for x in w))
        self.assertAlmostEqual(w[0], LR.R_WEIGHT_MIN, places=6)
        self.assertAlmostEqual(w[1], 1.0, places=6)
        self.assertAlmostEqual(w[2], 2.5, places=6)
        self.assertAlmostEqual(w[3], LR.R_WEIGHT_MAX, places=6)

    def test_weighted_fit_va_rank_khop_unweighted_khi_weight_bang_1(self):
        rows = [({"tech": 1.0, "sent": -0.2}, 1.0)] * 25 + [({"tech": -1.0, "sent": 0.2}, 0.0)] * 25
        m0 = LR.fit(rows, iters=200)
        m1 = LR.fit(rows, iters=200, weights=[1.0] * len(rows))
        self.assertAlmostEqual(m0["b"], m1["b"], places=9)
        for k in LR.FEATURES:
            self.assertAlmostEqual(m0["w"][k], m1["w"][k], places=9)
        self.assertEqual(LR.rank_features(rows), LR.rank_features(rows, weights=[1.0] * len(rows)))

    def test_time_decay_uu_tien_regime_moi_khi_regime_doi(self):
        # 120 mau cu (30..25 ngay truoc): tech duong => THUA; 60 mau moi (gan ref_ts): tech duong => THANG
        day = 86400.0
        rows = []
        samples = []
        for i in range(120):
            x = 1.0 if i % 2 == 0 else -1.0
            y = 0.0 if x > 0 else 1.0
            rows.append(({k: (x if k == "tech" else 0.0) for k in LR.FEATURES}, y))
            samples.append({"exit_ts": float(i) * 0.1 * day, "r_mult": 1.0})
        for i in range(60):
            x = 1.0 if i % 2 == 0 else -1.0
            y = 1.0 if x > 0 else 0.0
            rows.append(({k: (x if k == "tech" else 0.0) for k in LR.FEATURES}, y))
            samples.append({"exit_ts": 40.0 * day + float(i) * 0.05 * day, "r_mult": 1.0})

        m_flat = LR.fit(rows, iters=300)
        w_decay = LR.sample_weights(samples, half_life_days=3.0)
        m_decay = LR.fit(rows, iters=300, weights=w_decay)
        self.assertLess(m_flat["w"]["tech"], 0.0, "khong decay bi qua khu ap dao")
        self.assertGreater(m_decay["w"]["tech"], 0.0, "time-decay phai hoc theo regime moi")

        m_tune = LR.tune_walk_forward(rows, l2_grid=(0.01, 0.1), k_grid=(1, 5),
                                      iters=150, workers=1, samples=samples, half_life_days=3.0)
        self.assertGreater(m_tune["w"]["tech"], 0.0)

    def test_tune_walk_forward_dung_max_train_ts_nhan_qua_tung_fold(self):
        day = 86400.0
        rows = [({k: (1.0 if (i % 2 == 0 and k == "tech") else 0.0) for k in LR.FEATURES},
                 1.0 if i % 2 == 0 else 0.0) for i in range(80)]
        samples = [{"exit_ts": float(i + 1) * day, "r_mult": 1.0} for i in range(80)]
        seen_refs = []
        orig_sw = LR.sample_weights

        def spy_sw(sub, **kw):
            seen_refs.append((len(sub), kw.get("ref_ts")))
            return orig_sw(sub, **kw)

        orig = LR.sample_weights
        LR.sample_weights = spy_sw
        try:
            LR.tune_walk_forward(rows, l2_grid=(0.05,), k_grid=(3,), iters=50, workers=1,
                                 samples=samples, half_life_days=7.0, r_weight=True)
        finally:
            LR.sample_weights = orig

        # Fold 1 (40 mau => ref_ts=40*day), Fold 2 (60 mau => ref_ts=60*day), Final (80 mau => ref_ts=80*day)
        self.assertIn((40, 40.0 * day), seen_refs)
        self.assertIn((60, 60.0 * day), seen_refs)
        self.assertIn((80, 80.0 * day), seen_refs)
        for n_sub, ref_val in seen_refs:
            self.assertEqual(ref_val, float(n_sub) * day)

    def test_blocked_avg_r_va_allowed_avg_r_khong_trong_so_va_cli_flags(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            d = base / "logs"
            d.mkdir(parents=True, exist_ok=True)
            lines = []
            day = 86400.0
            for i in range(160):
                # tech=-1 => thua -1.2R (de bi chan khi edge < -0.30); tech=+1 => thang +2.0R
                good = (i % 2 == 0)
                feats = {k: 0.0 for k in L.FEATURES}
                feats["tech"] = 1.0 if good else -1.0
                r_val = 2.0 if good else -1.2
                lines.append(json.dumps({
                    "ts": float(i) * day, "event": "OPEN",
                    "pair": "C%d/USDT:USDT" % i, "direction": "LONG", "feats": feats,
                }))
                lines.append(json.dumps({
                    "ts": float(i) * day + 3600.0, "event": "CLOSE",
                    "pair": "C%d/USDT:USDT" % i, "direction": "LONG",
                    "pnl": r_val, "won": good, "r": r_val, "reason": "TP" if good else "SL",
                }))
            (d / "journal.jsonl").write_text("\n".join(lines), encoding="utf-8")

            r = LR.refit_one("T", base, holdout=0.25, iters=400, l2=0.01,
                             half_life_days=14.0, r_weight=True)
            self.assertFalse(r["neutral"])
            self.assertGreater(r["blocked_pct_test"], 0.0)
            self.assertIsNotNone(r["blocked_avg_r"])
            self.assertIsNotNone(r["allowed_avg_r"])
            self.assertLess(r["blocked_avg_r"], 0.0)
            self.assertGreater(r["allowed_avg_r"], 0.0)
            self.assertEqual(r["half_life_days"], 14.0)
            self.assertTrue(r["r_weight"])

            # Kiem tra CLI flags --half-life-days va --r-weight (co lap tren temp dir)
            import io
            from contextlib import redirect_stdout
            from unittest import mock

            buf = io.StringIO()
            with mock.patch.object(LR, "ROOT", base), redirect_stdout(buf):
                rc = LR.main(["--target", "testnet", "--half-life-days", "7", "--r-weight",
                              "--holdout", "0.25", "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(len(payload), 1)
            self.assertEqual(payload[0]["half_life_days"], 7.0)
            self.assertTrue(payload[0]["r_weight"])

    def test_pair_trades_rich_journal_hygiene_filters_and_legacy_fee(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            logs = base / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            (logs / ".split_ts").write_text("1000.0\n", encoding="utf-8")
            feats = {k: 0.25 for k in L.FEATURES}
            rows = [
                # Pre-split DEMO trade (0 < ts < 1000.0) -> skipped
                {"ts": 500.0, "event": "OPEN", "pair": "PRE/USDT:USDT", "direction": "LONG", "feats": feats},
                {"ts": 600.0, "event": "CLOSE", "pair": "PRE/USDT:USDT", "direction": "LONG", "pnl": 5.0, "r": 1.0, "reason": "TP"},
                # Void OPEN + valid OPEN + void CLOSE -> void rows skipped
                {"ts": 1100.0, "event": "OPEN", "pair": "VOID/USDT:USDT", "direction": "LONG", "feats": feats, "void": True},
                {"ts": 1105.0, "event": "OPEN", "pair": "VOID/USDT:USDT", "direction": "LONG", "feats": feats},
                {"ts": 1150.0, "event": "CLOSE", "pair": "VOID/USDT:USDT", "direction": "LONG", "pnl": 2.0, "r": 1.0, "reason": "TP", "void": True},
                # Adopted OPEN (both adopted=True and reason="ADOPT") -> skipped
                {"ts": 1200.0, "event": "OPEN", "pair": "ADP1/USDT:USDT", "direction": "LONG", "feats": feats, "adopted": True},
                {"ts": 1210.0, "event": "CLOSE", "pair": "ADP1/USDT:USDT", "direction": "LONG", "pnl": 1.0, "r": 1.0, "reason": "TP"},
                {"ts": 1220.0, "event": "OPEN", "pair": "ADP2/USDT:USDT", "direction": "SHORT", "feats": feats, "reason": "ADOPT"},
                {"ts": 1230.0, "event": "CLOSE", "pair": "ADP2/USDT:USDT", "direction": "SHORT", "pnl": 1.0, "r": 1.0, "reason": "TP"},
                # Legacy CLOSE without `fee` -> deducts 0.001 * entry * qty = 0.001 * 100 * 10 = 1.0
                {"ts": 1300.0, "event": "OPEN", "pair": "LEG/USDT:USDT", "direction": "LONG", "feats": feats, "entry": 100.0, "qty": 10.0},
                {"ts": 1350.0, "event": "CLOSE", "pair": "LEG/USDT:USDT", "direction": "LONG", "pnl": 5.0, "r": 2.0, "reason": "TP"},
                # New CLOSE with explicit `fee` -> NOT deducted again
                {"ts": 1400.0, "event": "OPEN", "pair": "NEW/USDT:USDT", "direction": "LONG", "feats": feats, "entry": 100.0, "qty": 10.0},
                {"ts": 1450.0, "event": "CLOSE", "pair": "NEW/USDT:USDT", "direction": "LONG", "pnl": 4.0, "r": 1.6, "fee": 1.0, "reason": "TP"},
            ]
            jp = logs / "journal.jsonl"
            jp.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")

            st: dict = {}
            rich = LR.pair_trades_rich(jp, stats=st)
            self.assertEqual([x["pair"] for x in rich], ["LEG/USDT:USDT", "NEW/USDT:USDT"])
            self.assertEqual(st["pre_split_skipped"], 2)
            self.assertEqual(st["void_skipped"], 2)
            self.assertEqual(st["adopted_skipped"], 2)
            self.assertEqual(st["fee_adjusted"], 1)

            leg = rich[0]
            self.assertAlmostEqual(leg["pnl"], 4.0, places=6)
            self.assertAlmostEqual(leg["r_mult"], 2.0 * (4.0 / 5.0), places=6)
            new = rich[1]
            self.assertAlmostEqual(new["pnl"], 4.0, places=6)
            self.assertAlmostEqual(new["r_mult"], 1.6, places=6)

            # Turning off flags restores legacy behavior (void still always skipped)
            st_raw: dict = {}
            raw = LR.pair_trades_rich(
                jp, stats=st_raw, respect_split=False, skip_adopted=False, deduct_legacy_fee=False
            )
            self.assertEqual(len(raw), 5)
            self.assertEqual(st_raw["pre_split_skipped"], 0)
            self.assertEqual(st_raw["adopted_skipped"], 0)
            self.assertEqual(st_raw["fee_adjusted"], 0)


if __name__ == "__main__":
    unittest.main()
