"""Test state_sync: đồng bộ STATE.md + logic tự động sang LIVE (thuần tuý, không gọi sàn).

Lưu ý an toàn: test KHÔNG được tạo `logs/.live_flipped` thật (sẽ vô hiệu hoá auto-live)
và KHÔNG gọi `restart_bot()` / `git_commit_push()`.
"""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import state_sync as SS


def setUpModule():
    """(B-107) `SS.log()` ghi vao logs/state_sync.log THAT: chuyen sang file tam cho ca module."""
    tmp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(tmp.cleanup)
    p = mock.patch.object(SS, "SYNC_LOG", Path(tmp.name) / "state_sync.log")
    p.start()
    unittest.addModuleCleanup(p.stop)


def _journal(path: str, n_win: int = 4, n_loss: int = 2) -> str:
    ts = time.time() - 3600
    with open(path, "w", encoding="utf-8") as f:
        for i in range(n_win + n_loss):
            f.write(json.dumps({"ts": ts + i, "event": "OPEN", "pair": "BTC/USDT:USDT",
                                "direction": "LONG", "entry": 100.0, "qty": 1.0,
                                "strategy": "NONE"}) + "\n")
            win = i < n_win
            f.write(json.dumps({"ts": ts + i + 30, "event": "CLOSE", "pair": "BTC/USDT:USDT",
                                "direction": "LONG", "won": win, "r": 2.0 if win else -1.0,
                                "pnl": 10.0 if win else -5.0}) + "\n")
    return path


def _cfg(**kw):
    base = dict(testnet=True, dry_run=False, live_confirm=False, leverage=8,
                max_total_risk_pct=2.0, risk_state_path="", balance_usdt=1000.0,
                risk_per_trade_pct=1.0, max_positions=4, api_key="k", api_secret="s",
                auto_live_armed=False, auto_live_min_equity=100.0)
    base.update(kw)
    return SimpleNamespace(**base)


class TestSetEnvValues(unittest.TestCase):
    def test_thay_key_co_san(self):
        out = SS.set_env_values("A=1\nBINANCE_TESTNET=true\nC=3\n",
                                {"BINANCE_TESTNET": "false"})
        self.assertIn("BINANCE_TESTNET=false", out)
        self.assertIn("A=1", out)
        self.assertIn("C=3", out)
        self.assertNotIn("BINANCE_TESTNET=true", out)

    def test_them_key_chua_co(self):
        out = SS.set_env_values("A=1\n", {"LIVE_CONFIRM": "true"})
        self.assertIn("LIVE_CONFIRM=true", out)
        self.assertTrue(out.endswith("\n"))

    def test_nhieu_key_cung_luc(self):
        out = SS.set_env_values("RISK_PER_TRADE_PCT=1.0\nMAX_POSITIONS=4\n",
                                {"RISK_PER_TRADE_PCT": "0.5", "MAX_POSITIONS": "3"})
        self.assertIn("RISK_PER_TRADE_PCT=0.5", out)
        self.assertIn("MAX_POSITIONS=3", out)


class TestDecideGoLive(unittest.TestCase):
    def setUp(self):
        self.ok_ready = {"ok": True, "blockers": []}
        self.ok_guard = {"ok": True, "blockers": []}

    def test_chua_bat_armed_thi_khong_doi(self):
        ok, why = SS.decide_go_live(self.ok_ready, self.ok_guard, 500.0, False, False)
        self.assertFalse(ok)
        self.assertIn("AUTO_LIVE_ARMED", why)

    def test_da_doi_1_lan_thi_khong_doi_lai(self):
        ok, why = SS.decide_go_live(self.ok_ready, self.ok_guard, 500.0, True, True)
        self.assertFalse(ok)
        self.assertIn("marker", why)

    def test_live_ready_chua_dat_thi_khong_doi(self):
        ok, why = SS.decide_go_live({"ok": False, "blockers": ["n=291 < 300"]},
                                    self.ok_guard, 500.0, True, False)
        self.assertFalse(ok)
        self.assertIn("live_ready CHUA dat", why)
        self.assertIn("291", why)

    def test_live_guard_chan_thi_khong_doi(self):
        ok, why = SS.decide_go_live(self.ok_ready,
                                    {"ok": False, "blockers": ["kill-switch"]},
                                    500.0, True, False)
        self.assertFalse(ok)
        self.assertIn("live_guard CHAN", why)

    def test_khong_doc_duoc_vi_that_thi_khong_doi(self):
        ok, why = SS.decide_go_live(self.ok_ready, self.ok_guard, None, True, False)
        self.assertFalse(ok)
        self.assertIn("fail-safe", why)

    def test_vi_that_duoi_nguong_thi_khong_doi(self):
        ok, why = SS.decide_go_live(self.ok_ready, self.ok_guard, 50.0, True, False, 100.0)
        self.assertFalse(ok)
        self.assertIn("50.00", why)

    def test_du_het_dieu_kien_thi_doi(self):
        ok, why = SS.decide_go_live(self.ok_ready, self.ok_guard, 500.0, True, False, 100.0)
        self.assertTrue(ok, why)
        self.assertIn("500.00", why)


class TestCollectAndRender(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.jp = _journal(str(self.tmp / "j.jsonl"))
        self.hb = self.tmp / "heartbeat.json"
        self.managed = self.tmp / "managed.json"
        self.learner = self.tmp / "learner.json"
        self.risk = self.tmp / "risk.json"
        self.hb.write_text(json.dumps({"ts": time.time(), "pid": 123, "round": 7,
                                       "phase": "end", "equity": 4321.0}), encoding="utf-8")
        self.managed.write_text(json.dumps({"trades": {
            "BTC/USDT:USDT": {"direction": "SHORT", "qty": 0.01, "entry": 80000.0,
                              "sl": 81000.0, "tp": 78000.0, "mfe_r": 0.5},
            "SOL/USDT:USDT": {"direction": "SHORT", "qty": 3.0, "entry": 108.0,
                              "sl": 111.0, "tp": 102.0, "partial_done": True}}}),
            encoding="utf-8")
        self.learner.write_text(json.dumps({"n": 144, "b": 0.5, "w": {}}), encoding="utf-8")
        self.risk.write_text(json.dumps({"tripped": False, "reason": ""}), encoding="utf-8")
        for name, val in (("HEARTBEAT", self.hb), ("MANAGED", self.managed),
                          ("LEARNER", self.learner)):
            p = mock.patch.object(SS, name, val)
            p.start()
            self.addCleanup(p.stop)

    def _collect(self, **cfg_kw):
        return SS.collect(_cfg(risk_state_path=str(self.risk), **cfg_kw), journal=self.jp)

    def test_snapshot_doc_dung_file_state(self):
        snap = self._collect()
        self.assertEqual(snap["journal"]["n"], 6)
        self.assertEqual(snap["bot"]["pid"], 123)
        self.assertTrue(snap["bot"]["alive"])
        self.assertEqual(len(snap["positions"]), 2)
        self.assertEqual(snap["positions"][0]["symbol"], "BTC/USDT:USDT")
        self.assertEqual(snap["learner"]["n_updates"], 144)
        self.assertFalse(snap["kill_switch"]["tripped"])
        self.assertEqual(snap["equity_demo"], 4321.0)
        self.assertIn("windows", snap)

    def test_snapshot_kill_switch_tripped(self):
        self.risk.write_text(json.dumps({"tripped": True, "reason": "loss ngay"}),
                             encoding="utf-8")
        snap = self._collect()
        self.assertTrue(snap["kill_switch"]["tripped"])
        self.assertIn("loss ngay", SS.render_md(snap))

    def test_render_md_co_du_thong_tin(self):
        md = SS.render_md(self._collect())
        for needle in ("STATE.md", "TỰ ĐỘNG SINH", "Cổng sang LIVE", "Vị thế đang quản lý",
                       "BTC/USDT:USDT", "AUTO_LIVE_ARMED", "CONTEXT.md"):
            self.assertIn(needle, md)
        self.assertIn("TESTNET (demo)", md)


class TestGitBin(unittest.TestCase):
    def test_tra_duong_dan_ton_tai_hoac_fallback(self):
        """Bug thật 09/10: `subprocess.run(["git",...])` lỗi WinError 2 trong process con
        của supervisor -> phải dùng đường dẫn tuyệt đối (hoặc fallback "git")."""
        p = SS._git_bin()
        self.assertTrue(p == "git" or Path(p).exists(), p)
        self.assertTrue(p.lower().endswith("git.exe") or p == "git", p)


class TestLiveKeys(unittest.TestCase):
    """(09/10) Khe key LIVE rieng: BINANCE_LIVE_API_KEY/SECRET."""

    def test_key_pair_uu_tien_live(self):
        self.assertEqual(SS.key_pair(_cfg(live_api_key="LK", live_api_secret="LS"))[2], "live")
        self.assertTrue(SS.has_live_keys(_cfg(live_api_key="LK", live_api_secret="LS")))
        # chi co 1 nua -> khong dung
        self.assertEqual(SS.key_pair(_cfg(live_api_key="LK"))[2], "api")
        self.assertFalse(SS.has_live_keys(_cfg()))

    def test_khong_co_key_live_thi_khong_doi(self):
        ok, why = SS.decide_go_live({"ok": True, "blockers": []}, {"ok": True, "blockers": []},
                                    500.0, True, False, 10.0, live_keys=False)
        self.assertFalse(ok)
        self.assertIn("BINANCE_LIVE_API_KEY", why)

    def test_go_live_ghi_key_live_vao_env(self):
        import risk_tier
        envp = Path(tempfile.mkdtemp()) / ".env"
        envp.write_text("BINANCE_API_KEY=demo_key\nBINANCE_API_SECRET=demo_secret\n"
                        "BINANCE_LIVE_API_KEY=live_key\nBINANCE_LIVE_API_SECRET=live_secret\n"
                        "BINANCE_TESTNET=true\n", encoding="utf-8")
        marker = Path(tempfile.mkdtemp()) / ".live_flipped"
        with mock.patch.object(SS, "FLIP_MARKER", marker):
            res = SS.go_live(_cfg(live_api_key="live_key", live_api_secret="live_secret"),
                             "test", env_path=envp, tier=risk_tier.tier_for(50))
        self.assertTrue(res["ok"], res)
        txt = envp.read_text(encoding="utf-8")
        self.assertIn("BINANCE_API_KEY=live_key", txt)
        self.assertIn("BINANCE_API_SECRET=live_secret", txt)
        self.assertIn("BINANCE_LIVE_API_KEY=live_key", txt)   # giu nguyen khe live
        self.assertIn("BINANCE_TESTNET=false", txt)


class TestAsDict(unittest.TestCase):
    """(11/10) `heartbeat.json` từng là số trần ⇒ `state_sync` crash; nay đọc kiểu gì cũng an toàn."""

    def test_dict_giu_nguyen(self):
        self.assertEqual(SS.as_dict({"a": 1}), {"a": 1})

    def test_so_tran_thanh_rong(self):
        self.assertEqual(SS.as_dict(1791652772.73), {})
        self.assertEqual(SS.as_dict(None), {})
        self.assertEqual(SS.as_dict([1, 2]), {})
        self.assertEqual(SS.as_dict("abc"), {})


class TestLiveEquityDiag(unittest.TestCase):
    """(09/10) Chẩn đoán key LIVE: ghi lại mã lỗi THẬT + thử lại khi lỗi ngắt quãng."""

    def test_request_ip_from_error(self):
        from exchange import request_ip_from_error
        msg = ('binance {"code":-2015,"msg":"Invalid API-key, IP, or permissions '
               'for action, request ip: 222.253.53.82"}')
        self.assertEqual(request_ip_from_error(msg), "222.253.53.82")
        self.assertEqual(request_ip_from_error("khong co ip nao"), "")
        self.assertEqual(request_ip_from_error(None), "")

    def test_real_equity_ghi_lai_ma_loi(self):
        class FakeEx:
            last_error = 'AuthenticationError: binance {"code":-2015,...}'

            def __init__(self, **kw):
                pass

            def fetch_balance_usdt(self):
                return None

        with mock.patch("exchange.BinanceFutures", FakeEx):
            self.assertIsNone(SS.real_equity_usdt(_cfg(live_api_key="LK", live_api_secret="LS")))
        self.assertIn("-2015", SS.last_live_error())

    def test_health_ghi_nhan_do_on_dinh(self):
        calls = {"n": 0}

        class FakeEx:
            last_error = ""

            def __init__(self, **kw):
                pass

            def fetch_balance_usdt(self):
                calls["n"] += 1
                return None if calls["n"] < 3 else 42.0

        with mock.patch("exchange.BinanceFutures", FakeEx):
            h = SS.real_equity_health(_cfg(live_api_key="LK", live_api_secret="LS"),
                                      tries=5, sleep_s=0.0)
        self.assertEqual(h["tries"], 5)
        self.assertEqual(h["ok_n"], 3)
        self.assertEqual(h["min_ok"], 4)      # 80% cua 5
        self.assertFalse(h["stable"])         # 3/5 < 4 => KHONG sang LIVE
        self.assertEqual(h["eq"], 42.0)

    def test_health_on_dinh_thi_qua(self):
        class FakeEx:
            last_error = ""

            def __init__(self, **kw):
                pass

            def fetch_balance_usdt(self):
                return 21.5

        with mock.patch("exchange.BinanceFutures", FakeEx):
            h = SS.real_equity_health(_cfg(live_api_key="LK", live_api_secret="LS"),
                                      tries=5, sleep_s=0.0)
        self.assertTrue(h["stable"])
        self.assertEqual(h["ok_n"], 5)
        self.assertEqual(h["eq"], 21.5)

    def test_health_het_lan_van_loi(self):
        class FakeEx:
            last_error = "loi"

            def __init__(self, **kw):
                pass

            def fetch_balance_usdt(self):
                return None

        with mock.patch("exchange.BinanceFutures", FakeEx):
            h = SS.real_equity_health(_cfg(live_api_key="LK", live_api_secret="LS"),
                                      tries=2, sleep_s=0.0)
        self.assertIsNone(h["eq"])
        self.assertFalse(h["stable"])
        self.assertEqual(h["err"], "loi")

    def test_chot_4b_key_khong_on_dinh_thi_khong_sang_live(self):
        ok, why = SS.decide_go_live({"ok": True, "blockers": []}, {"ok": True, "blockers": []},
                                    500.0, True, False, 10.0, live_keys=True, key_stable=False)
        self.assertFalse(ok)
        self.assertIn("KHONG on dinh", why)
        # key on dinh -> qua
        ok2, why2 = SS.decide_go_live({"ok": True, "blockers": []}, {"ok": True, "blockers": []},
                                      500.0, True, False, 10.0, live_keys=True, key_stable=True)
        self.assertTrue(ok2, why2)


class TestGoLive(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.envp = self.tmp / ".env"
        self.envp.write_text("BINANCE_TESTNET=true\nLIVE_CONFIRM=false\n"
                             "RISK_PER_TRADE_PCT=1.0\nMAX_POSITIONS=4\nKEEP=1\n",
                             encoding="utf-8")
        self.marker = self.tmp / ".live_flipped"
        p = mock.patch.object(SS, "FLIP_MARKER", self.marker)
        p.start()
        self.addCleanup(p.stop)

    def test_go_live_doi_env_va_ap_muc_rui_ro(self):
        import risk_tier
        tier = risk_tier.tier_for(50)          # 20-100 -> muc "can bang"
        res = SS.go_live(_cfg(), "test reason", env_path=self.envp, tier=tier)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["tier"], "balanced")
        txt = self.envp.read_text(encoding="utf-8")
        self.assertIn("BINANCE_TESTNET=false", txt)
        self.assertIn("LIVE_CONFIRM=true", txt)
        self.assertIn("RISK_PER_TRADE_PCT=0.5", txt)
        self.assertIn("MAX_POSITIONS=2", txt)
        self.assertIn("SYMBOLS=SOL/USDT:USDT,XRP/USDT:USDT,LINK/USDT:USDT", txt)
        self.assertIn("KEEP=1", txt)                              # không làm hỏng dòng khác
        self.assertTrue((self.tmp / ".env.bak-live").exists())     # có backup
        self.assertTrue(self.marker.exists())                      # marker = chỉ đổi 1 lần

    def test_go_live_khong_co_tier_thi_dung_muc_thap_nhat(self):
        res = SS.go_live(_cfg(), "x", env_path=self.envp)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["tier"], "reduced")
        txt = self.envp.read_text(encoding="utf-8")
        self.assertIn("MAX_POSITIONS=1", txt)

    def test_go_live_env_khong_ton_tai_tra_loi(self):
        res = SS.go_live(_cfg(), "x", env_path=self.tmp / "khong-co.env")
        self.assertFalse(res["ok"])


class TestStrictLiveReadyNotify(unittest.TestCase):
    def _rep(self, ok=True, n7=25, n14=30, n30=68):
        return {
            "ok": ok,
            "blockers": [] if ok else ["PF(R) < 1.2"],
            "windows": {
                7: {"n": n7, "bot": {"n": n7}},
                14: {"n": n14, "bot": {"n": n14}},
                30: {"n": n30, "bot": {"n": n30}},
            },
        }

    def test_chua_du_20_lenh_bot_7_14_ngay_thi_chua_bao(self):
        with tempfile.TemporaryDirectory() as tmp:
            q, tg = [], []
            res = SS.notify_when_testnet_ready(
                _cfg(testnet=True), Path(tmp),
                rep_ready=self._rep(ok=True, n7=4, n14=5, n30=68),
                enqueue_fn=lambda msg, **kw: q.append((msg, kw)),
                tg_fn=lambda cfg, text: tg.append(text),
            )
            self.assertFalse(res["ok"])
            self.assertFalse(res["notified"])
            self.assertEqual(q, [])
            self.assertEqual(tg, [])
            self.assertEqual(len(res["missing_samples"]), 2)

    def test_dat_chuan_thi_bao_1_lan_va_reset_marker_khi_tut_nguong(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            q, tg = [], []
            enq = lambda msg, **kw: q.append((msg, kw))
            tgs = lambda cfg, text: tg.append(text)
            r1 = SS.notify_when_testnet_ready(
                _cfg(testnet=True), base, rep_ready=self._rep(True, 22, 25, 60),
                enqueue_fn=enq, tg_fn=tgs)
            r2 = SS.notify_when_testnet_ready(
                _cfg(testnet=True), base, rep_ready=self._rep(True, 22, 25, 60),
                enqueue_fn=enq, tg_fn=tgs)
            self.assertTrue(r1["notified"])
            self.assertFalse(r2["notified"])
            self.assertTrue(r2["already_notified"])
            self.assertEqual(len(q), 1)
            self.assertEqual(len(tg), 1)
            r3 = SS.notify_when_testnet_ready(
                _cfg(testnet=True), base, rep_ready=self._rep(False, 22, 25, 60),
                enqueue_fn=enq, tg_fn=tgs)
            self.assertFalse(r3["ready"])
            r4 = SS.notify_when_testnet_ready(
                _cfg(testnet=True), base, rep_ready=self._rep(True, 23, 26, 61),
                enqueue_fn=enq, tg_fn=tgs)
            self.assertTrue(r4["notified"])
            self.assertEqual(len(q), 2)
            self.assertEqual(len(tg), 2)

    def test_tut_nguong_tu_dong_dong_cau_hoi_live_ready_trong_ops_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            open_p = base / "logs" / "ops_questions.json"
            done_p = base / "logs" / "ops_queue.json"
            open_p.parent.mkdir(parents=True, exist_ok=True)
            open_p.write_text(json.dumps([
                {"id": 1, "status": "OPEN", "question": "TESTNET DA DAT CHUAN SANG LIVE: ..."},
                {"id": 2, "status": "OPEN", "question": "Cau hoi khac"},
            ]), encoding="utf-8")
            (base / "logs" / SS.READY_NOTIFY_FILE).write_text(
                json.dumps({"ready": True, "ts": 1000.0}), encoding="utf-8")
            res = SS.notify_when_testnet_ready(
                _cfg(testnet=True), base, rep_ready=self._rep(False, 10, 12, 50))
            self.assertFalse(res["ready"])
            self.assertTrue(res.get("auto_resolved"))
            remaining = json.loads(open_p.read_text(encoding="utf-8"))
            self.assertEqual([x["id"] for x in remaining], [2])
            resolved = json.loads(done_p.read_text(encoding="utf-8"))
            self.assertEqual(len(resolved), 1)
            self.assertEqual(resolved[0]["status"], "AUTO_RESOLVED")


if __name__ == "__main__":
    unittest.main()
