"""Standalone CLI smoke tests for tools that import hermes_guards."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import winproc  # noqa: E402

CLI_TOOLS = (
    "tools/selfops.py",
    "tools/ops_queue.py",
    "tools/harness_audit.py",
    "tools/watch_regress.py",
    "tools/council_daemon.py",
)


def _env_without_pythonpath() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k.upper() != "PYTHONPATH"}


class TestSelfopsCli(unittest.TestCase):
    """Verify tool scripts run standalone from outside repo without PYTHONPATH."""

    def test_tools_help_without_pythonpath(self):
        env = _env_without_pythonpath()
        tmp_cwd = tempfile.gettempdir()
        # Note: selfops.py --json still writes logs/autonomy.jsonl in run(), so
        # only --help is strictly read-only for standalone subprocess tests.
        for rel_path in CLI_TOOLS:
            script = ROOT / rel_path
            with self.subTest(tool=rel_path):
                res = winproc.run_hidden(
                    [sys.executable, str(script), "--help"],
                    cwd=tmp_cwd,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                combined = (res.stdout or "") + "\n" + (res.stderr or "")
                self.assertNotIn("ModuleNotFoundError", combined)
                self.assertEqual(res.returncode, 0, f"{rel_path} failed: {combined}")
                self.assertTrue((res.stdout or "").strip(), f"{rel_path} produced empty help")


if __name__ == "__main__":
    unittest.main()
