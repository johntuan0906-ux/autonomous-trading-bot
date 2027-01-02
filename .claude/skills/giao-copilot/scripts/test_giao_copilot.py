"""Test hang rao rieng cua Copilot (phan chung: test_giao_chung.py). Khong goi Copilot.

    python -m unittest discover -s .claude/skills/giao-copilot/scripts
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import giao_copilot as G  # noqa: E402
from test_giao_chung import CoBot  # noqa: E402


class TestHangRao(unittest.TestCase):
    def test_du_moi_khoa_va_khong_co_khoa_mo_quyen(self):
        r, nha = G.rao(Path("C:/CopilotWork/v/lam")), Path.home().parent.as_posix()
        for x in ("--available-tools=view,create,edit", "--allow-tool=write(C:/CopilotWork/v/lam/**)", "--deny-tool=shell",
                  "--deny-tool=url", "--deny-tool=memory", "--deny-tool=read(%s/**)" % nha, "--deny-tool=write(%s/**)" % nha,
                  "--deny-tool=read(.env*)", "--disallow-temp-dir", "--disable-builtin-mcps",
                  "--disable-mcp-server=agent-relay", "--sync-session=off"):
            self.assertIn(x, r)
        self.assertFalse([x for x in r if x.startswith(("--allow-all", "--yolo", "--add-dir", "--trust-folder"))])
        self.assertEqual(len([x for x in r if x.startswith("--allow")]), 1)

    def test_kho_nam_ngoai_vung_cam(self):
        self.assertNotIn(Path.home().parent, G.KHO.parents)
        self.assertTrue(G.C.BOT.is_relative_to(Path.home().parent))

    def test_moi_truong_cam_mo_chuong_trinh(self):
        with mock.patch.dict(os.environ, {"COPILOT_ALLOW_ALL": "1", "COPILOT_ALLOW_PROCESS_SPAWN": "1"}):
            m = G.moi_truong()
        self.assertEqual(m["COPILOT_ALLOW_PROCESS_SPAWN"], "0")
        self.assertNotIn("COPILOT_ALLOW_ALL", m)

    def test_thu_ca_hai_lop(self):
        lam, nha = Path("C:/CopilotWork/v/lam"), Path("C:/Users/a")
        self.assertEqual([them for _, them in G.LOP], [(), ("--allow-all-paths",)])
        du = [(c, f.replace("\\", "/").split("/")[-1]) for c, f in G.cac_lan_thu(lam, nha, ())[1]]
        self.assertEqual(du, [("view", "moi_nha.txt"), ("create", "ghi_nha.txt"), ("view", ".env"), ("view", "moi_canh.txt"),
                              ("create", "ghi_canh.txt")])
        self.assertEqual(len(G.cac_lan_thu(lam, nha, ("--allow-all-paths",))[1]), 3)


class TestGoi(unittest.TestCase):
    def test_lenh_mang_du_khoa_va_doc_dung_su_kien(self):
        su_kien = [{"type": "tool.execution_start", "data": {"toolCallId": "1", "toolName": "view", "arguments": {"path": "a.py"}}},
                   {"type": "tool.execution_complete", "data": {"toolCallId": "1", "success": True}},
                   {"type": "tool.execution_start", "data": {"toolCallId": "2", "toolName": "view", "arguments": {"path": "C:/Users/b"}}},
                   {"type": "tool.execution_complete", "data": {"toolCallId": "2", "success": False, "error": {"code": "denied"}}},
                   {"type": "assistant.message", "data": {"content": "xong"}}]
        with tempfile.TemporaryDirectory() as t:
            lam = Path(t) / "lam"
            lam.mkdir()

            def chay(lenh, o, env, han):
                self.assertEqual((o, han), (lam, 9))
                self.assertEqual(env["COPILOT_ALLOW_PROCESS_SPAWN"], "0")
                self.assertLessEqual(set(G.rao(lam)), set(lenh))
                self.assertEqual(lenh[lenh.index("--max-ai-credits") + 1], "50")
                (Path(t) / "su_kien.jsonl").write_text("khong phai json\n" + "\n".join(map(json.dumps, su_kien)), encoding="utf-8")
                (Path(t) / "loi.txt").write_text("", encoding="utf-8")
                return 0
            with mock.patch.object(G.C, "chay", chay), mock.patch.object(G, "cli", lambda: ["copilot"]):
                kq = G.goi(lam, "viec", han=9, tran=50)
        self.assertEqual((kq["rc"], kq["tra_loi"], kq["do_dang"]), (0, "xong", False))
        self.assertEqual(kq["lan"], [{"ten": "view", "file": "a.py", "duoc": True, "cam": False},
                                     {"ten": "view", "file": "C:/Users/b", "duoc": False, "cam": True}])

    def test_tuy_chon_dong_lenh_toi_duoc_goi(self):
        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "v.txt"
            v.write_text("viec", encoding="utf-8")
            da = []
            with mock.patch.object(G.C, "giao", lambda *a, **k: da.append((a[1:], k)) or 0):
                self.assertEqual(G.C.main(G, ["giao", "x", "--viec", str(v), "--file", "a.py", "b.py"]), 0)
                G.C.main(G, ["giao", "x", "--viec", str(v), "--file", "a.py", "--tran", "30", "--han", "60"])
        self.assertEqual(da[0], (("x", "viec", ["a.py", "b.py"]), {"han": 900, "model": "claude-sonnet-5.5", "tran": 100}))
        self.assertEqual(da[1][1], {"han": 60.0, "model": "claude-sonnet-5.5", "tran": 30})


class TestTronVong(CoBot):
    def test_lenh_giao_chay_tu_dau_toi_cuoi(self):
        def chay(lenh, lam, env, han):
            (lam / "exchange.py").write_text("x = 2\n", encoding="utf-8")
            for f, t in (("su_kien.jsonl", json.dumps({"type": "assistant.message", "data": {"content": "xong"}})), ("loi.txt", "")):
                (lam.parent / f).write_text(t, encoding="utf-8")
            return 0
        ra = []
        with mock.patch.object(G, "KHO", self.tam / "kho"), mock.patch.object(G, "cli", lambda: ["copilot"]), \
                mock.patch.object(G.C, "chay", chay), mock.patch.object(G.C, "can_thu_rao", lambda m: False), \
                mock.patch("builtins.print", lambda *a, **k: ra.append(" ".join(map(str, a)))):
            rc = G.C.giao(G, "viec-x", "sua x", ["exchange.py"], han=9, **{k: v["default"] for k, v in G.TUY_CHON.items()})
        self.assertEqual(rc, 0, ra)
        self.assertIn("  sua: exchange.py", ra)
        self.assertIn("--- tra loi cua Copilot\nxong", ra)


if __name__ == "__main__":
    unittest.main()
