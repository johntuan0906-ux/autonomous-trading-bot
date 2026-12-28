# -*- coding: utf-8 -*-
"""Tests for tools/auto_live_ops.py and state_sync hook."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import auto_live_ops as ALO  # noqa: E402
import hermes_guards as HG   # noqa: E402


def _make_pair(base: Path):
    tn = base / "tn"
    lv = base / "lv"
    for d in (tn, lv):
        for sub in ("tools", "tests", "golden", "scorecard", "security", "notebooks", "logs"):
            (d / sub).mkdir(parents=True, exist_ok=True)
    return tn, lv


def _seed_tn_lv(tn: Path, lv: Path):
    (tn / "bot.py").write_text("print('v2')\n", encoding="utf-8")
    (tn / "_tail.py").write_text("print('scratch')\n", encoding="utf-8")
    (tn / "tools" / "ops.py").write_text("print('ops')\n", encoding="utf-8")
    (tn / "tests" / "test_bot.py").write_text("def test_ok(): pass\n", encoding="utf-8")
    (tn / "golden" / "baseline.json").write_text("{}\n", encoding="utf-8")
    (tn / "scorecard" / "entry_scorecard.json").write_text("{}\n", encoding="utf-8")
    (tn / "security" / "findings.json").write_text("{}\n", encoding="utf-8")
    (tn / "notebooks" / "nb.ipynb").write_text("{}\n", encoding="utf-8")
    (tn / "OPERATIONS.md").write_text("# OPS\n\n- tools/ops.py\n", encoding="utf-8")
    (tn / "CONTEXT.md").write_text("# CTX new\n", encoding="utf-8")
    (tn / "LESSONS.md").write_text("# TN LESSONS\n", encoding="utf-8")
    (tn / "STATE.md").write_text("# TN STATE\n", encoding="utf-8")

    (lv / "bot.py").write_text("print('v1')\n", encoding="utf-8")
    (lv / "_chk.py").write_text("print('live probe')\n", encoding="utf-8")
    (lv / "tools" / "agent_workflow.py").write_text("# ONLY_LIVE\n", encoding="utf-8")
    (lv / "tests" / "test_agent_workflow.py").write_text("# ONLY_LIVE test\n", encoding="utf-8")
    (lv / "OPERATIONS.md").write_text(
        "# OLD OPS\n- tools/agent_workflow.py: custom LIVE bullet\n",
        encoding="utf-8",
    )
    (lv / "LESSONS.md").write_text("# LIVE LESSONS KEEP\n", encoding="utf-8")
    (lv / "STATE.md").write_text("# LIVE STATE KEEP\n", encoding="utf-8")
    (lv / ".env").write_text("BINANCE_TESTNET=false\n", encoding="utf-8")
    (lv / "logs" / "risk_state.json").write_text(
        json.dumps({"tripped": True, "reason": "daily loss", "trip_ts": 12345.0}),
        encoding="utf-8",
    )


class TestSyncVerifiedLiveParity(unittest.TestCase):
    def test_fail_closed_on_dirty_git_and_bad_receipt_and_non_flat(self):
        with tempfile.TemporaryDirectory() as tmp:
            tn, lv = _make_pair(Path(tmp))
            _seed_tn_lv(tn, lv)

            r_git = ALO.sync_verified_live_parity(
                tn, lv,
                git_status_fn=lambda _d: {"ok": False, "reason": "dirty bot.py"},
                receipt_fn=lambda _d: {"ok": True},
                live_flat_fn=lambda _d: {"ok": True},
            )
            self.assertFalse(r_git["ok"])
            self.assertEqual(r_git["gate"], "git_clean")
            self.assertEqual((lv / "bot.py").read_text(encoding="utf-8"), "print('v1')\n")

            r_rcpt = ALO.sync_verified_live_parity(
                tn, lv,
                git_status_fn=lambda _d: {"ok": True},
                receipt_fn=lambda _d: {"ok": False, "reason": "mismatch"},
                live_flat_fn=lambda _d: {"ok": True},
            )
            self.assertFalse(r_rcpt["ok"])
            self.assertEqual(r_rcpt["gate"], "verify_receipt")

            r_flat = ALO.sync_verified_live_parity(
                tn, lv,
                git_status_fn=lambda _d: {"ok": True},
                receipt_fn=lambda _d: {"ok": True},
                live_flat_fn=lambda _d: {"ok": False, "deferred": True, "reason": "1 pos"},
            )
            self.assertFalse(r_flat["ok"])
            self.assertTrue(r_flat["deferred"])
            self.assertEqual(r_flat["gate"], "live_flat")

    def test_git_clean_ignores_state_md_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            tn = Path(tmp)
            fake = SimpleNamespace(returncode=0, stdout=" M STATE.md\n", stderr="")
            with mock.patch.object(ALO.subprocess, "run", return_value=fake):
                self.assertTrue(ALO._default_git_clean(tn)["ok"])
            fake_dirty = SimpleNamespace(returncode=0, stdout=" M STATE.md\n M bot.py\n", stderr="")
            with mock.patch.object(ALO.subprocess, "run", return_value=fake_dirty):
                res = ALO._default_git_clean(tn)
                self.assertFalse(res["ok"])
                self.assertEqual(res["dirty"], ["bot.py"])

    def test_sync_preserves_live_only_and_reloads_on_py_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            tn, lv = _make_pair(Path(tmp))
            _seed_tn_lv(tn, lv)
            calls = []

            res = ALO.sync_verified_live_parity(
                tn, lv,
                reload_live=True,
                git_status_fn=lambda _d: {"ok": True},
                receipt_fn=lambda _d: {"ok": True},
                live_flat_fn=lambda _d: {"ok": True},
                stop_live_fn=lambda _d: calls.append("stop") or {"ok": True},
                run_task_fn=lambda name: calls.append(f"run:{name}") or {"ok": True},
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["synced"])
            self.assertTrue(res["reloaded"])
            self.assertEqual(calls, ["stop", "run:ATB-Supervisor-Live"])
            self.assertIn("bot.py", res["py_changed"])
            self.assertEqual((lv / "bot.py").read_text(encoding="utf-8"), "print('v2')\n")
            self.assertEqual((lv / "tools" / "agent_workflow.py").read_text(encoding="utf-8"), "# ONLY_LIVE\n")
            self.assertEqual((lv / "tests" / "test_agent_workflow.py").read_text(encoding="utf-8"), "# ONLY_LIVE test\n")
            self.assertEqual((lv / "LESSONS.md").read_text(encoding="utf-8"), "# LIVE LESSONS KEEP\n")
            self.assertEqual((lv / "STATE.md").read_text(encoding="utf-8"), "# LIVE STATE KEEP\n")
            self.assertEqual((lv / ".env").read_text(encoding="utf-8"), "BINANCE_TESTNET=false\n")
            self.assertIn("agent_workflow.py: custom LIVE bullet", (lv / "OPERATIONS.md").read_text(encoding="utf-8"))
            self.assertTrue((lv / "_chk.py").is_file())
            self.assertFalse((lv / "_tail.py").exists())
            self.assertTrue(res["parity"]["ok"])

            # Second run with no changes -> no reload
            calls.clear()
            res2 = ALO.sync_verified_live_parity(
                tn, lv,
                reload_live=True,
                git_status_fn=lambda _d: {"ok": True},
                receipt_fn=lambda _d: {"ok": True},
                live_flat_fn=lambda _d: {"ok": True},
                stop_live_fn=lambda _d: calls.append("stop") or {"ok": True},
                run_task_fn=lambda name: calls.append(f"run:{name}") or {"ok": True},
            )
            self.assertTrue(res2["ok"])
            self.assertFalse(res2["synced"])
            self.assertFalse(res2["reloaded"])
            self.assertEqual(calls, [])


class TestAutoResumeLiveWhenReady(unittest.TestCase):
    def _ready_cfg(self, **kw):
        defaults = dict(
            testnet=True,
            auto_resume_atb_live=True,
            auto_live_min_equity=10.0,
            max_atr_pct=0.02,
            atr_period=14,
            live_api_key="k",
            live_api_secret="s",
        )
        defaults.update(kw)
        return SimpleNamespace(**defaults)

    def _ready_rep(self, ok=True, n_bot=25):
        wins = {d: {"n": n_bot, "bot": {"n": n_bot}} for d in (7, 14, 30)}
        return {"ok": ok, "windows": wins, "blockers": [] if ok else ["pf low"]}

    def _sync_both(self, tn: Path, lv: Path):
        for rel in ("bot.py", "tools/ops.py", "tests/test_bot.py"):
            src = tn / rel
            dst = lv / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())

    def test_each_gate_blocks_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tn, lv = _make_pair(Path(tmp))
            _seed_tn_lv(tn, lv)
            self._sync_both(tn, lv)

            # Gate 1: armed=False
            r1 = ALO.auto_resume_live_when_ready(self._ready_cfg(auto_resume_atb_live=False), tn, lv)
            self.assertEqual(r1["blocked_by"], "gate1")

            # Gate 2: n_bot < 20
            r2 = ALO.auto_resume_live_when_ready(
                self._ready_cfg(), tn, lv,
                live_ready_fn=lambda _c: self._ready_rep(ok=True, n_bot=10),
                live_guard_fn=lambda _c: {"ok": True},
            )
            self.assertEqual(r2["blocked_by"], "gate2")

            # Gate 3: parity mismatch
            (lv / "bot.py").write_text("print('stale')\n", encoding="utf-8")
            r3 = ALO.auto_resume_live_when_ready(
                self._ready_cfg(), tn, lv,
                live_ready_fn=lambda _c: self._ready_rep(ok=True, n_bot=25),
                live_guard_fn=lambda _c: {"ok": True},
            )
            self.assertEqual(r3["blocked_by"], "gate3")
            self._sync_both(tn, lv)

            # Gate 4: BTC ATR >= 2%
            r4 = ALO.auto_resume_live_when_ready(
                self._ready_cfg(), tn, lv,
                live_ready_fn=lambda _c: self._ready_rep(ok=True, n_bot=25),
                live_guard_fn=lambda _c: {"ok": True},
                btc_atr_fn=lambda *_: 0.025,
            )
            self.assertEqual(r4["blocked_by"], "gate4")

            # Gate 5: LIVE non-flat
            r5 = ALO.auto_resume_live_when_ready(
                self._ready_cfg(), tn, lv,
                live_ready_fn=lambda _c: self._ready_rep(ok=True, n_bot=25),
                live_guard_fn=lambda _c: {"ok": True},
                btc_atr_fn=lambda *_: 0.01,
                live_flat_fn=lambda _d: {"ok": False, "reason": "1 open order"},
            )
            self.assertEqual(r5["blocked_by"], "gate5")

            # Gate 6: unstable key health
            r6 = ALO.auto_resume_live_when_ready(
                self._ready_cfg(), tn, lv,
                live_ready_fn=lambda _c: self._ready_rep(ok=True, n_bot=25),
                live_guard_fn=lambda _c: {"ok": True},
                btc_atr_fn=lambda *_: 0.01,
                live_flat_fn=lambda _d: {"ok": True},
                equity_health_fn=lambda _c: {"ok_n": 3, "tries": 5, "stable": False, "eq": 45.0},
            )
            self.assertEqual(r6["blocked_by"], "gate6")
            self.assertTrue((lv / "logs" / "risk_state.json").is_file())

    def test_happy_path_resumes_once_per_trip_ts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tn, lv = _make_pair(Path(tmp))
            _seed_tn_lv(tn, lv)
            self._sync_both(tn, lv)
            (lv / "logs" / "ops_questions.json").write_text(
                json.dumps([{"id": 1, "ts": 100.0, "question": "KILL-SWITCH: tripped", "status": "OPEN"}]),
                encoding="utf-8",
            )
            tg_msgs = []
            res = ALO.auto_resume_live_when_ready(
                self._ready_cfg(), tn, lv,
                now=1798200000.0,
                live_ready_fn=lambda _c: self._ready_rep(ok=True, n_bot=25),
                live_guard_fn=lambda _c: {"ok": True},
                btc_atr_fn=lambda *_: 0.011,
                live_flat_fn=lambda _d: {"ok": True},
                equity_health_fn=lambda _c: {"ok_n": 5, "tries": 5, "stable": True, "eq": 46.3},
                tg_fn=lambda _c, m: tg_msgs.append(m) or True,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["resumed"])
            self.assertFalse((lv / "logs" / "risk_state.json").exists())
            self.assertTrue(Path(res["backup"]).is_file())
            self.assertTrue((lv / ALO.RESUMED_MARKER_REL).is_file())
            self.assertEqual(res["resolved_ops"], 1)
            self.assertEqual(len(tg_msgs), 1)
            self.assertEqual(json.loads((lv / "logs" / "ops_questions.json").read_text(encoding="utf-8")), [])

            # If risk_state reappears with same trip_ts, Gate 1 blocks re-resuming
            (lv / "logs" / "risk_state.json").write_text(
                json.dumps({"tripped": True, "reason": "daily loss", "trip_ts": 12345.0}),
                encoding="utf-8",
            )
            res2 = ALO.auto_resume_live_when_ready(self._ready_cfg(), tn, lv)
            self.assertFalse(res2["resumed"])
            self.assertEqual(res2["blocked_by"], "gate1")

    #: 28/12/2026 03:00 UTC
    SANG = 1798426800.0

    def _resume(self, tn, lv, now):
        """Moi chot khac deu dat -> ket qua chi phu thuoc dieu dang thu."""
        return ALO.auto_resume_live_when_ready(
            self._ready_cfg(), tn, lv, now=now,
            live_ready_fn=lambda _c: self._ready_rep(ok=True, n_bot=25),
            live_guard_fn=lambda _c: {"ok": True},
            btc_atr_fn=lambda *_: 0.01,
            live_flat_fn=lambda _d: {"ok": True},
            equity_health_fn=lambda _c: {"ok_n": 5, "tries": 5, "stable": True, "eq": 45.0},
            resolve_ops_fn=lambda _d: [],
            tg_fn=lambda _c, _m: True,
        )

    def _ngat(self, lv, trip_ts):
        (lv / "logs" / "risk_state.json").write_text(
            json.dumps({"tripped": True, "reason": "daily loss", "trip_ts": trip_ts}), encoding="utf-8")

    def test_ngat_lai_trong_ngay_thi_doi_sang_ngay_moi(self):
        """(28/12, B-116) Go trong cung ngay = moc lo ngay dat lai => MAX_DAILY_LOSS_PCT het tac dung:
        truoc day LIVE lo 6%, bi ngat, 30 phut sau duoc go, lo tiep 6%..."""
        with tempfile.TemporaryDirectory() as tmp:
            tn, lv = _make_pair(Path(tmp))
            _seed_tn_lv(tn, lv)
            self._sync_both(tn, lv)
            self.assertTrue(self._resume(tn, lv, self.SANG)["resumed"], "ngat tu lau -> duoc mo")
            for phut in (30, 60, 1200):              # van la ngay 28/12 theo UTC
                now = self.SANG + phut * 60
                self._ngat(lv, now - 60)
                r = self._resume(tn, lv, now)
                self.assertFalse(r["resumed"], "ngat lai trong ngay ma van mo sau %d phut" % phut)
                self.assertEqual(r["blocked_by"], "gate1")
                self.assertTrue((lv / "logs" / "risk_state.json").is_file())
            r = self._resume(tn, lv, self.SANG + 22 * 3600)      # 29/12 01:00 UTC
            self.assertTrue(r["resumed"], "sang ngay UTC moi -> duoc xet lai")

    def test_khong_ro_luc_ngat_thi_khong_tu_mo(self):
        with tempfile.TemporaryDirectory() as tmp:
            tn, lv = _make_pair(Path(tmp))
            _seed_tn_lv(tn, lv)
            self._sync_both(tn, lv)
            for la in (None, 0, "hong"):
                self._ngat(lv, la)
                r = self._resume(tn, lv, self.SANG)
                self.assertFalse(r["resumed"], "trip_ts=%r" % (la,))
                self.assertEqual(r["blocked_by"], "gate1")

    def test_testnet_vua_tu_go_thi_chua_mo_live(self):
        """(28/12, B-115) TESTNET nay tu go kill-switch, nen `tripped: false` chua du de coi la sach."""
        with tempfile.TemporaryDirectory() as tmp:
            tn, lv = _make_pair(Path(tmp))
            _seed_tn_lv(tn, lv)
            self._sync_both(tn, lv)
            for gio, mo in ((1, False), (23, False), (25, True)):
                (tn / "logs" / "risk_state.json").write_text(
                    json.dumps({"tripped": False, "last_auto_reset": self.SANG - gio * 3600}),
                    encoding="utf-8")
                r = self._resume(tn, lv, self.SANG)
                self.assertEqual(r["resumed"], mo, "TESTNET tu go cach day %d gio" % gio)
                if not mo:
                    self.assertEqual(r["blocked_by"], "gate2")


if __name__ == "__main__":
    unittest.main()
