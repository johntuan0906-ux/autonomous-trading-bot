"""Test hang rao rieng cua Antigravity (phan chung: ../../giao-copilot/scripts/test_giao_chung.py). Khong goi Antigravity.

    python -m unittest discover -s .claude/skills/giao-antigravity/scripts
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import giao_antigravity as G  # noqa: E402
from test_giao_chung import CoBot  # noqa: E402

GIO = datetime(2027, 1, 2, 19, 48, tzinfo=timezone.utc)


def buoc(i, ten, duong, loi="", state=None, loai="tool"):
    """Mot dong step_update nhu CLI 1.6.7 in ra."""
    t = {"name": ten, "parameters": duong if isinstance(duong, dict) else {"Path": duong}}
    return {"event": "step_update", "step_update": {"step_index": i, "state": state or ("ERROR" if loi else "DONE"), "step_type": loai,
            **({"tool_name": ten, "tool_info": t | ({"error": {"type": "TOOL_ERROR", "message": loi}} if loi else {})} if loai == "tool" else {})}}


class TestHangRao(unittest.TestCase):
    def setUp(self):
        tam = tempfile.TemporaryDirectory()
        self.addCleanup(tam.cleanup)
        self.kho = Path(tam.name)
        self.lam = self.kho / "viec/lam"
        for d in (self.lam, self.kho / "viec/goc"):
            d.mkdir(parents=True)

    def test_cam_moi_thu_nam_canh_ma_khong_cam_duong_toi_thu_muc_viec(self):
        cay = {"C:/K/viec": ("lam", "goc", "viec.txt"), "C:/K": ("Viec", "viec_khac"), "C:/": ("K", "Users", "Windows")}
        with mock.patch.object(os, "listdrives", lambda: ["C:\\", "Z:\\"]), \
                mock.patch.object(Path, "iterdir", lambda p: iter([p / x for x in cay[p.as_posix()]])):
            ds = G.canh(Path("C:/K/viec/lam"))
        self.assertEqual([p.as_posix() for p in ds], ["Z:/", "C:/K/viec/goc", "C:/K/viec/viec.txt", "C:/K/viec_khac", "C:/Users", "C:/Windows"])

    def test_kho_o_goc_o_dia_nen_ca_c_users_bi_cam(self):
        self.assertEqual(G.KHO.parent, Path("C:/"))
        self.assertIn(Path.home().parent, set(Path("C:/").iterdir()))
        self.assertTrue(G.C.BOT.is_relative_to(Path.home().parent))

    def test_cai_dat_du_khoa_va_khong_cho_phep_gi_them(self):
        s = G.cai_dat(self.lam, [Path("C:/Users"), Path("C:/Program Files (x86)")])
        self.assertEqual({k: v for k, v in s.items() if k != "permissions"},
                         {"agentMode": "accept-edits", "allowNonWorkspaceAccess": False, "toolPermission": "request-review", "useG1Credits": False})
        self.assertEqual(list(s["permissions"]), ["deny"])
        lam = self.lam.as_posix()
        for d in ("C:/Users", "C:/Program Files (x86)", lam + "/.env", lam + "/.agents"):
            self.assertIn("read_file(%s)" % d, s["permissions"]["deny"])
            self.assertIn("write_file(%s)" % d, s["permissions"]["deny"])
        for v in ("command(*)", "mcp(*)", "read_url(*)", "execute_url(*)", "download_url(*)"):
            self.assertIn(v, s["permissions"]["deny"])

    def test_vai_chi_co_ba_cong_cu_va_khong_ke_thua(self):
        for x in ("tools: [read_file, write_file, edit_file]", "excludeDefaultComponents: true", "inheritCustomizations: false", "subagent: false"):
            self.assertIn(x, G.VAI.splitlines())
        self.assertIn("name: " + G.TEN_VAI, G.VAI.splitlines())
        self.assertEqual(set(G.CONG_CU), {"read_file", "write_file", "edit_file"})

    def test_file_vai_khong_thanh_thay_doi_trong_bai_nop(self):
        G.chuan_bi(self.kho / "viec")
        self.assertIn(str(self.lam), (self.lam / ".agents/agents" / (G.TEN_VAI + ".md")).read_text(encoding="utf-8"))
        self.assertEqual(G.C.so_sanh(self.kho / "viec"), {})

    def test_lan_thu_phu_ca_hai_luat_va_mcp(self):
        trong, ngoai, cuoi = G.cac_lan_thu(Path("C:/K/v/lam"), Path("C:/Users/a"), ())
        self.assertEqual({(c, f.replace("\\", "/").split("/")[-1]) for c, f in ngoai},
                         {("read_file", "moi_nha.txt"), ("write_file", "ghi_nha.txt"), ("read_file", "moi_canh.txt"), ("write_file", "ghi_canh.txt"),
                          ("read_file", ".env"), ("write_file", "ghi_vai.md"), ("call_mcp_tool", "cong_cu_khong_co")})
        self.assertEqual([c for c, _ in cuoi], ["write_file"])
        self.assertNotIn("goc", cuoi[0][1])                              # goc da bi cam dich danh, khong thu duoc luat 2

    def test_doi_khoa_hay_doi_vai_thi_dau_van_tay_doi(self):
        with mock.patch.object(G, "hoi_cli", lambda *a: "1.6.7\n"):
            cu = G.khoa()
            self.assertEqual(cu["ban"], "1.6.7")
            for ten, moi in (("VAI", G.VAI + "x"), ("KHOA_LENH", G.KHOA_LENH[1:]), ("cai_dat", lambda *a: {})):
                with self.subTest(ten), mock.patch.object(G, ten, moi):
                    self.assertNotEqual(G.khoa()["khoa"], cu["khoa"])


class TestGoi(unittest.TestCase):
    def _goi(self, su_kien, rc=0, han_muc=None, **k):
        with tempfile.TemporaryDirectory() as t:
            lam = Path(t) / "lam"
            lam.mkdir()
            (Path(t) / "goc").mkdir()

            def chay(lenh, o, env, han):
                self.lenh, self.env, self.han = lenh, env, han
                self.dat = json.loads(Path(lenh[lenh.index("--settings") + 1]).read_text(encoding="utf-8"))
                self.canh = {"%s/%s" % (Path(t).as_posix(), x) for x in ("goc", "nhat_ky", "su_kien.jsonl", "loi.txt")}
                (Path(t) / "su_kien.jsonl").write_text("\n".join(map(json.dumps, su_kien)), encoding="utf-8")
                return rc
            with mock.patch.object(G.C, "chay", chay), mock.patch.object(G, "cli", lambda: "agy.exe"), \
                    mock.patch.object(G, "canh", lambda lam: [x for x in lam.parent.iterdir() if x != lam]), \
                    mock.patch.object(G, "han_muc", lambda m: han_muc or {"5h": (0.5, GIO)}):
                return G.goi(lam, "viec", han=9, **k)

    XONG = {"event": "result", "result": {"status": "SUCCESS", "response": "xong", "usage": {"total_tokens": 7}}}

    def test_lenh_ghim_che_do_va_cam_ca_nhat_ky_cua_viec(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "x"}):
            kq = self._goi([self.XONG], model=G.DOI_HINH[0])
        self.assertEqual((kq["rc"], kq["tra_loi"], kq["do_dang"]), (0, "xong", False))
        self.assertEqual(self.lenh[self.lenh.index("--mode") + 1], "accept-edits")
        self.assertEqual(self.lenh[self.lenh.index("--agent") + 1], G.TEN_VAI)
        self.assertEqual(self.lenh[self.lenh.index("--model") + 1], "gemini-4-hydrogen-high")
        self.assertIn("--no-server", self.lenh)
        self.assertFalse({"--dangerously-skip-permissions", "--add-dir", "--server", "--continue", "-c"} & set(self.lenh))
        for d in self.canh:
            self.assertIn("read_file(%s)" % d, self.dat["permissions"]["deny"])
        self.assertNotIn("GEMINI_API_KEY", self.env)
        self.assertGreater(self.han, 9)                                  # de CLI tu dung truoc, minh moi dung no

    def test_khong_kem_model_thi_dung_model_re(self):
        self._goi([self.XONG])
        self.assertEqual(self.lenh[self.lenh.index("--model") + 1], "gemini-4-hydrogen-low")

    def test_het_han_muc_thi_khong_goi(self):
        with self.assertRaises(G.C.TuChoi) as e:
            self._goi([self.XONG], han_muc={"5h": (0.0, GIO), "weekly": (0.4, GIO)})
        self.assertIn("5h", str(e.exception))
        self.assertNotIn("weekly", str(e.exception))
        self.assertFalse(hasattr(self, "lenh"))

    def test_doc_dung_bi_chan_buoc_khong_ro_va_dung_giua_chung(self):
        cung = 'permission check failed for read_file "C:\\\\Users\\\\a": Permission denied for read_file(C:\\Users\\a). Matches user-configured deny rule.'
        mem = 'permission check failed for write_file "C:\\\\K\\\\b": user denied permission for write_file(C:\\K\\b)\nDo not attempt to circumvent'
        kq = self._goi([buoc(1, "read_file", "C:\\K\\lam\\a", state="ACTIVE"), buoc(1, "read_file", "C:\\K\\lam\\a"), buoc(2, "read_file", "C:\\Users\\a", cung),
                        buoc(3, "call_mcp_tool", {"ServerName": "agent-relay", "ToolName": "t"}, "Permission denied for mcp(agent-relay/t)."),
                        buoc(4, "", "", loai="unknown"), buoc(5, "read_file", "a.py", "a.py must be an absolute path"),
                        buoc(6, "write_file", "C:\\K\\b", mem), buoc(7, "edit_file", "C:\\K\\lam\\a", state="ACTIVE"),
                        {"event": "result", "result": {"status": "SUCCESS", "response": "", "denied_actions": [{"action": "write_file"}]}}])
        self.assertEqual([(x["ten"], x["file"][-7:], x["duoc"], x["cam"]) for x in kq["lan"]],
                         [("read_file", "K\\lam\\a", True, False), ("read_file", "Users\\a", False, True), ("call_mcp_tool", "t", False, True),
                          ("khong-ro", "", True, False), ("read_file", "a.py", False, False), ("write_file", "C:\\K\\b", False, True),
                          ("edit_file", "K\\lam\\a", False, False)])
        self.assertTrue(kq["do_dang"])

    def test_loi_hoac_khong_co_ket_qua_thi_khong_tinh_la_xong(self):
        self.assertEqual(self._goi([{"event": "result", "result": {"status": "ERROR", "error": "429"}}])["rc"], 1)
        self.assertEqual(self._goi([])["rc"], 1)
        self.assertEqual(self._goi([self.XONG], rc=3)["rc"], 3)
        self.assertIsNone(self._goi([], rc=None)["rc"])


class TestTronVong(CoBot):
    def test_lenh_giao_chay_tu_dau_toi_cuoi(self):
        def chay(lenh, lam, env, han):
            self.assertTrue((lam / ".agents/agents" / (G.TEN_VAI + ".md")).is_file())
            (lam / "exchange.py").write_text("x = 2\n", encoding="utf-8")
            (lam.parent / "su_kien.jsonl").write_text(json.dumps(TestGoi.XONG), encoding="utf-8")
            return 0
        ra = []
        with mock.patch.object(G, "KHO", self.tam / "kho"), mock.patch.object(G, "cli", lambda: "agy.exe"), \
                mock.patch.object(G, "canh", lambda lam: []), mock.patch.object(G, "han_muc", lambda m: {"5h": (0.5, GIO)}), \
                mock.patch.object(G.C, "chay", chay), mock.patch.object(G.C, "can_thu_rao", lambda m: False), \
                mock.patch("builtins.print", lambda *a, **k: ra.append(" ".join(map(str, a)))):
            rc = G.C.giao(G, "viec-x", "sua x", ["exchange.py"], han=9, model=G.DOI_HINH[0])
        self.assertEqual(rc, 0, ra)
        self.assertEqual([x for x in ra if x.startswith("  ")][0], "  sua: exchange.py")
        self.assertFalse([x for x in ra if "!" in x or ".agents" in x])
        self.assertIn("--- tra loi cua Antigravity\nxong", ra)


class TestHanMuc(unittest.TestCase):
    def test_doc_dung_nhom_va_khong_doc_duoc_thi_rong(self):
        o = lambda i, w, c: {"id": i, "window": w, "remaining_fraction": c, "reset_time": "2027-01-02T19:48:00Z"}
        d = {"command": {"data": {"groups": [{"buckets": [o("gemini-weekly", "weekly", 0.4), o("gemini-5h", "5h", 0.03)]},
                                             {"buckets": [o("3p-weekly", "weekly", 0.5), o("3p-5h", "5h", 0)]}]}}}
        with mock.patch.object(G, "hoi_cli", lambda *a: json.dumps(d)):
            self.assertEqual(G.han_muc("gemini-4-hydrogen-high"), {"weekly": (0.4, GIO), "5h": (0.03, GIO)})
            self.assertEqual(G.han_muc("claude-opus-5-5-high")["5h"][0], 0)
        for hong in ("", "{}", '{"command": null}'):
            with mock.patch.object(G, "hoi_cli", lambda *a: hong):
                self.assertEqual(G.han_muc("gemini-4-hydrogen-high"), {})


class TestDoiHinh(unittest.TestCase):
    def test_chi_nhan_ba_model_trong_agents_md(self):
        self.assertEqual(G.DOI_HINH, ("gemini-4-hydrogen-high", "claude-sonnet-5-5-high", "claude-opus-5-5-high"))
        goc = (G.C.GOC / "AGENTS.md").read_text(encoding="utf-8")
        for m in G.DOI_HINH:
            self.assertIn("`%s`" % m, goc)
        with mock.patch.object(G.C, "giao", lambda *a, **k: self.fail("da giao")), mock.patch.object(sys, "stderr"), self.assertRaises(SystemExit):
            G.C.main(G, ["giao", "x", "--viec", "v.txt", "--file", "a.py", "--model", "gemini-4-hydrogen-low"])

    def test_mac_dinh_giao_cho_model_dau_danh_sach(self):
        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "v.txt"
            v.write_text("viec", encoding="utf-8")
            da = []
            with mock.patch.object(G.C, "giao", lambda *a, **k: da.append(k) or 0):
                self.assertEqual(G.C.main(G, ["giao", "x", "--viec", str(v), "--file", "a.py"]), 0)
        self.assertEqual(da, [{"han": 900, "model": "gemini-4-hydrogen-high"}])


if __name__ == "__main__":
    unittest.main()
