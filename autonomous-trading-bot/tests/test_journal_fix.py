# -*- coding: utf-8 -*-
"""Unit tests for `tools/journal_fix.py` (100% offline, mocked `_live_keys`)."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import journal_fix  # noqa: E402
import monitor_report as mr  # noqa: E402


def _open_rec(ts: float, pair: str = "ETH/USDT:USDT", direction: str = "SHORT",
              qty: float = 0.016, entry: float = 1708.79, **kw) -> dict:
    rec = {
        "ts": ts,
        "event": "OPEN",
        "pair": pair,
        "direction": direction,
        "entry": entry,
        "qty": qty,
        "sl": entry * 1.04,
        "tp": entry * 0.95,
        "strategy": "",
        "adopted": True,
        "reason": "ADOPT",
    }
    rec.update(kw)
    return rec


def _close_rec(ts: float, pair: str = "ETH/USDT:USDT", direction: str = "SHORT",
               qty: float = 0.016, entry: float = 1708.79, exit_: float = 1742.22,
               **kw) -> dict:
    rec = {
        "ts": ts,
        "event": "CLOSE",
        "pair": pair,
        "direction": direction,
        "entry": entry,
        "qty": qty,
        "exit_price": exit_,
        "r": -1.0,
        "won": False,
        "pnl": -0.53,
        "reason": "SL",
    }
    rec.update(kw)
    return rec


def _write_jsonl(path: Path, records: list[dict]) -> str:
    with open(path, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")
    return str(path)


def _read_jsonl(path: str) -> list[dict]:
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _run_main(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = journal_fix.main(argv)
    return rc, buf.getvalue()


class TestHeldTolerances(unittest.TestCase):
    def test_exact_match_and_symbol_fallback(self):
        live = {("BTC/USDT:USDT", 1.0, 50000.0)}
        self.assertTrue(journal_fix._held({"pair": "BTC/USDT:USDT", "qty": 1.0, "entry": 50000.0}, live))
        self.assertTrue(journal_fix._held({"symbol": "BTC/USDT:USDT", "qty": 1.0, "entry": 50000.0}, live))

    def test_symbol_mismatch_returns_false(self):
        live = {("BTC/USDT:USDT", 1.0, 50000.0)}
        self.assertFalse(journal_fix._held({"pair": "ETH/USDT:USDT", "qty": 1.0, "entry": 50000.0}, live))

    def test_qty_tolerance_2_percent(self):
        live = {("BTC/USDT:USDT", 100.0, 50000.0)}
        self.assertTrue(journal_fix._held({"pair": "BTC/USDT:USDT", "qty": 101.9, "entry": 50000.0}, live))
        self.assertTrue(journal_fix._held({"pair": "BTC/USDT:USDT", "qty": 98.1, "entry": 50000.0}, live))
        self.assertFalse(journal_fix._held({"pair": "BTC/USDT:USDT", "qty": 102.1, "entry": 50000.0}, live))
        self.assertFalse(journal_fix._held({"pair": "BTC/USDT:USDT", "qty": 97.9, "entry": 50000.0}, live))

    def test_entry_tolerance_half_percent(self):
        live = {("MOG/USDT:USDT", 64.7, 0.07963)}
        # Within 0.5% entry tolerance
        self.assertTrue(journal_fix._held({"pair": "MOG/USDT:USDT", "qty": 64.7, "entry": 0.08000}, live))
        # Outside 0.5% entry tolerance even though qty is within 2%
        self.assertFalse(journal_fix._held({"pair": "MOG/USDT:USDT", "qty": 64.2, "entry": 0.08004}, live))

    def test_multiple_positions_same_symbol_matches_correct_entry(self):
        live = {
            ("ETH/USDT:USDT", 1.0, 2000.0),
            ("ETH/USDT:USDT", 1.0, 2500.0),
        }
        self.assertTrue(journal_fix._held({"pair": "ETH/USDT:USDT", "qty": 1.0, "entry": 2505.0}, live))
        self.assertFalse(journal_fix._held({"pair": "ETH/USDT:USDT", "qty": 1.0, "entry": 2250.0}, live))

    def test_invalid_inputs_return_false(self):
        self.assertFalse(journal_fix._held({"pair": "BTC/USDT:USDT", "qty": "bad", "entry": 50000.0},
                                           {("BTC/USDT:USDT", 1.0, 50000.0)}))
        self.assertFalse(journal_fix._held({"pair": "BTC/USDT:USDT", "qty": 1.0, "entry": 50000.0},
                                           {("BTC/USDT:USDT", 0.0, 50000.0)}))
        self.assertFalse(journal_fix._held({"pair": "BTC/USDT:USDT", "qty": 1.0, "entry": 50000.0}, set()))


class TestJournalFixCli(unittest.TestCase):
    def test_dry_run_detects_duplicates_without_modifying_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            jpath = Path(tmp) / "journal.jsonl"
            records = [
                _open_rec(1000.0, pair="ETH/USDT:USDT", qty=0.016, entry=1708.79),
                _open_rec(2000.0, pair="ETH/USDT:USDT", qty=0.016, entry=1708.79),
                _close_rec(5000.0, pair="ETH/USDT:USDT", qty=0.016, entry=1708.79),
                _open_rec(6000.0, pair="BTC/USDT:USDT", direction="LONG", qty=0.5, entry=50000.0),
            ]
            tmp_j = _write_jsonl(jpath, records)
            before = jpath.read_text(encoding="utf-8")

            with patch.object(journal_fix, "_live_keys", side_effect=AssertionError("unexpected network call")):
                rc, out = _run_main(["--journal", tmp_j])

            self.assertEqual(rc, 0)
            self.assertEqual(jpath.read_text(encoding="utf-8"), before)
            self.assertEqual(list(Path(tmp).glob("*.bak-*")), [])
            self.assertIn("TRUNG", out)
            self.assertIn("1 ban ghi se duoc void", out)

    def test_apply_and_json_marks_dupe_creates_backup_and_preserves_other_trades(self):
        with tempfile.TemporaryDirectory() as tmp:
            jpath = Path(tmp) / "journal.jsonl"
            out_json = str(Path(tmp) / "report.json")
            records = [
                _open_rec(1000.0, pair="ETH/USDT:USDT", qty=0.016, entry=1708.79),
                _open_rec(2000.0, pair="ETH/USDT:USDT", qty=0.016, entry=1708.79),
                _close_rec(5000.0, pair="ETH/USDT:USDT", qty=0.016, entry=1708.79),
                _open_rec(3000.0, pair="SOL/USDT:USDT", direction="LONG", qty=2.0, entry=100.0),
                _close_rec(4000.0, pair="SOL/USDT:USDT", direction="LONG", qty=2.0, entry=100.0, exit_=110.0),
                _open_rec(6000.0, pair="BTC/USDT:USDT", direction="LONG", qty=0.5, entry=50000.0),
            ]
            tmp_j = _write_jsonl(jpath, records)
            before = jpath.read_text(encoding="utf-8")

            with patch.object(journal_fix, "_live_keys", side_effect=AssertionError("unexpected network call")):
                rc, _out = _run_main(["--journal", tmp_j, "--apply", "--json", out_json])

            self.assertEqual(rc, 0)
            self.assertTrue(os.path.exists(out_json))
            report = json.loads(Path(out_json).read_text(encoding="utf-8"))
            self.assertEqual(len(report["dupes"]), 1)
            self.assertTrue(report["result"]["applied"])
            self.assertEqual(report["result"]["matched"], 1)
            self.assertIsNone(report["stale"])
            self.assertEqual(report["still_before"], 2)

            bak_path = report["result"]["backup"]
            self.assertTrue(bak_path and os.path.exists(bak_path))
            self.assertEqual(Path(bak_path).read_text(encoding="utf-8"), before)

            raw = _read_jsonl(tmp_j)
            self.assertEqual(len(raw), len(records))
            voided = [r for r in raw if r.get("void") is True]
            self.assertEqual(len(voided), 1)
            self.assertEqual(voided[0]["pair"], "ETH/USDT:USDT")
            self.assertEqual(voided[0]["void_reason"], "DUP_OPEN")

            sol_recs = [r for r in raw if r.get("pair") == "SOL/USDT:USDT"]
            btc_recs = [r for r in raw if r.get("pair") == "BTC/USDT:USDT"]
            self.assertTrue(all(not r.get("void") for r in sol_recs))
            self.assertTrue(all(not r.get("void") for r in btc_recs))

            opens, closes = mr.load_journal(tmp_j, raw=True)
            _pairs, still = mr.match_pairs(opens, closes)
            self.assertEqual(len(still), 1)
            self.assertEqual(still[0]["pair"], "BTC/USDT:USDT")

    def test_void_stale_failsafe_when_live_keys_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            jpath = Path(tmp) / "journal.jsonl"
            out_json = str(Path(tmp) / "report.json")
            old_ts = time.time() - 5 * 86400.0
            records = [
                _open_rec(old_ts, pair="ETH/USDT:USDT", direction="LONG", qty=1.0, entry=2000.0),
            ]
            tmp_j = _write_jsonl(jpath, records)
            before = jpath.read_text(encoding="utf-8")

            with patch.object(journal_fix, "_live_keys", return_value=(set(), 0)) as mock_live:
                rc, out = _run_main(["--journal", tmp_j, "--void-stale", "--apply", "--json", out_json])

            self.assertEqual(rc, 0)
            mock_live.assert_called_once_with()
            self.assertEqual(jpath.read_text(encoding="utf-8"), before)
            self.assertEqual(list(Path(tmp).glob("*.bak-*")), [])
            self.assertIn("BO QUA --void-stale", out)

            report = json.loads(Path(out_json).read_text(encoding="utf-8"))
            self.assertEqual(report["stale"], {"matched": 0, "unmatched": 0, "backup": None, "applied": False})

    def test_void_stale_marks_old_unheld_orphan_when_live_has_other_symbol(self):
        with tempfile.TemporaryDirectory() as tmp:
            jpath = Path(tmp) / "journal.jsonl"
            out_json = str(Path(tmp) / "report.json")
            now = time.time()
            old_ts = now - 5 * 86400.0
            recent_ts = now - 3600.0
            records = [
                _open_rec(old_ts, pair="ETH/USDT:USDT", direction="LONG", qty=1.0, entry=2000.0),
                _open_rec(old_ts + 60.0, pair="BTC/USDT:USDT", direction="LONG", qty=1.0, entry=50000.0),
                _open_rec(recent_ts, pair="SOL/USDT:USDT", direction="SHORT", qty=5.0, entry=120.0),
            ]
            tmp_j = _write_jsonl(jpath, records)

            with patch.object(journal_fix, "_live_keys",
                              return_value=({("BTC/USDT:USDT", 1.0, 50000.0)}, 1)) as mock_live:
                rc, _out = _run_main(["--journal", tmp_j, "--void-stale", "--apply", "--json", out_json])

            self.assertEqual(rc, 0)
            mock_live.assert_called_once_with()

            report = json.loads(Path(out_json).read_text(encoding="utf-8"))
            self.assertEqual(report["stale"]["matched"], 1)
            self.assertTrue(report["stale"]["applied"])
            self.assertTrue(report["stale"]["backup"] and os.path.exists(report["stale"]["backup"]))

            raw = _read_jsonl(tmp_j)
            by_pair = {r["pair"]: r for r in raw}
            self.assertTrue(by_pair["ETH/USDT:USDT"].get("void") is True)
            self.assertEqual(by_pair["ETH/USDT:USDT"].get("void_reason"), "NO_FILL_EVIDENCE")
            self.assertFalse(by_pair["BTC/USDT:USDT"].get("void"))
            self.assertFalse(by_pair["SOL/USDT:USDT"].get("void"))

    def test_void_stale_dry_run_does_not_modify_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            jpath = Path(tmp) / "journal.jsonl"
            out_json = str(Path(tmp) / "report.json")
            old_ts = time.time() - 5 * 86400.0
            records = [
                _open_rec(old_ts, pair="ETH/USDT:USDT", direction="LONG", qty=1.0, entry=2000.0),
            ]
            tmp_j = _write_jsonl(jpath, records)
            before = jpath.read_text(encoding="utf-8")

            with patch.object(journal_fix, "_live_keys",
                              return_value=({("BTC/USDT:USDT", 1.0, 50000.0)}, 1)) as mock_live:
                rc, _out = _run_main(["--journal", tmp_j, "--void-stale", "--json", out_json])

            self.assertEqual(rc, 0)
            mock_live.assert_called_once_with()
            self.assertEqual(jpath.read_text(encoding="utf-8"), before)
            report = json.loads(Path(out_json).read_text(encoding="utf-8"))
            self.assertEqual(report["stale"]["matched"], 1)
            self.assertFalse(report["stale"]["applied"])


if __name__ == "__main__":
    unittest.main()
