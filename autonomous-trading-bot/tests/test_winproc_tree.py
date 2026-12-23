"""Unit tests cho winproc.run_tree & agents._subprocess_runner (ATB-P0-01)."""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import agents as AG  # noqa: E402
import winproc as WP  # noqa: E402


class _FakeProc:
    def __init__(self, pid=4321, rc=0, out="ok", err="", timeout_first=False, timeout_second=False):
        self.pid = pid
        self.returncode = rc
        self._out = out
        self._err = err
        self._timeout_first = timeout_first
        self._timeout_second = timeout_second
        self.calls = 0
        self.killed = False

    def communicate(self, timeout=None):
        self.calls += 1
        if self.calls == 1 and self._timeout_first:
            raise subprocess.TimeoutExpired(["fake"], timeout)
        if self.calls >= 2 and self._timeout_second:
            raise subprocess.TimeoutExpired(["fake"], timeout)
        return self._out, self._err

    def kill(self):
        self.killed = True


class TestWinprocRunTree(unittest.TestCase):
    def test_normal_exit_passes_devnull_and_returns_tuple(self):
        seen = {}
        proc = _FakeProc(pid=111, rc=0, out="hello", err="warn")

        def fake_popen(cmd, **kw):
            seen["cmd"] = cmd
            seen["kw"] = kw
            return proc

        rc, out, err = WP.run_tree(["echo", "hi"], timeout=5.0, popen_fn=fake_popen)
        self.assertEqual((rc, out, err), (0, "hello", "warn"))
        self.assertEqual(seen["kw"].get("stdin"), subprocess.DEVNULL)
        self.assertEqual(seen["kw"].get("encoding"), "utf-8")
        if sys.platform == "win32":
            self.assertEqual(seen["kw"].get("creationflags"), subprocess.CREATE_NO_WINDOW)

    def test_timeout_on_win32_invokes_taskkill_tree_for_own_pid_only(self):
        proc = _FakeProc(pid=9876, timeout_first=True)
        run_calls = []

        def fake_run(cmd, **kw):
            run_calls.append((cmd, kw))
            return mock.Mock(returncode=0)

        with mock.patch.object(WP.subprocess, "run", side_effect=fake_run):
            with self.assertRaises(subprocess.TimeoutExpired):
                WP.run_tree(
                    ["node", "cli.js"],
                    timeout=1.5,
                    popen_fn=lambda *a, **kw: proc,
                    platform="win32",
                )
        self.assertEqual(len(run_calls), 1)
        tk_cmd, _tk_kw = run_calls[0]
        self.assertEqual(tk_cmd, ["taskkill", "/F", "/T", "/PID", "9876"])
        self.assertNotIn("/IM", tk_cmd)
        self.assertEqual(proc.calls, 2)

    def test_grandchild_pipe_hold_drain_is_bounded_and_falls_back_to_kill(self):
        proc = _FakeProc(pid=5555, timeout_first=True, timeout_second=True)
        killed_pids = []
        with self.assertRaises(subprocess.TimeoutExpired):
            WP.run_tree(
                ["fake"],
                timeout=0.5,
                popen_fn=lambda *a, **kw: proc,
                kill_fn=lambda pid: killed_pids.append(pid),
            )
        self.assertEqual(killed_pids, [5555])
        self.assertTrue(proc.killed)

    def test_agents_subprocess_runner_delegates_to_run_tree(self):
        with mock.patch.object(WP, "run_tree", return_value=(0, "out", "err")) as m:
            res = AG._subprocess_runner(["cmd"], timeout=3.0, cwd=".", env={"A": "1"})
        self.assertEqual(res, (0, "out", "err"))
        m.assert_called_once_with(["cmd"], timeout=3.0, cwd=".", env={"A": "1"})


if __name__ == "__main__":
    unittest.main()
