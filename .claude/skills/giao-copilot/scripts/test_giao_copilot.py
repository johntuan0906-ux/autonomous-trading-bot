"""Test cac chot tu choi cua giao_copilot.py. Khong goi Copilot, khong dung du an that.

    python -m unittest discover -s .claude/skills/giao-copilot/scripts
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import giao_copilot as G  # noqa: E402


class CoBot(unittest.TestCase):
    """Mot du an gia: exchange.py, logs/ va .env bi gitignore."""

    def setUp(self):
        tam = tempfile.TemporaryDirectory()
        self.addCleanup(tam.cleanup)
        self.tam = Path(tam.name)
        self.bot = self.tam / "bot"
        self.key = "aB3" + "xY7zQ" * 12 + "k"                 # 64 ky tu, kieu key san
        for f, t in ((".gitignore", ".env\nlogs/\n"), (".env", "BINANCE_API_KEY=%s\nAGENT_LOCAL_API_KEY=llamafile\n"
                     "TELEGRAM_CHAT_ID='1234567890'\n" % self.key), (".env.example", "BINANCE_API_KEY=\n"),
                     ("exchange.py", "x = 1\n"), ("tests/test_a.py", "y = 1\n"), ("logs/journal.jsonl", "{}\n")):
            (self.bot / f).parent.mkdir(parents=True, exist_ok=True)
            (self.bot / f).write_text(t, encoding="utf-8")
        (self.tam / "ngoai.py").write_text("z = 1\n", encoding="utf-8")
        for lenh in (["init", "-q"], ["config", "user.email", "ai-do@vi-du.test"], ["add", "-A"]):
            subprocess.run(["git", *lenh], cwd=self.bot, check=True, capture_output=True)


class TestChonFile(CoBot):
    def test_nhan_file_du_an_ca_file_moi_chua_add(self):
        (self.bot / "moi.py").write_text("m = 1\n", encoding="utf-8")
        self.assertEqual(G.chon_file(["tests\\test_a.py", "exchange.py", "moi.py"], self.bot),
                         ["exchange.py", "moi.py", "tests/test_a.py"])

    def test_tu_choi_env_log_va_duong_ra_ngoai(self):
        for x in (".env", ".env.example", "logs/journal.jsonl", "../ngoai.py", "tests/../../ngoai.py", "khong_co.py", "tests",
                  str(self.bot / "exchange.py"), "/etc/passwd", "../atb-live/exchange.py", "exchange.py:dong"):
            with self.subTest(x), self.assertRaises(G.TuChoi):
                G.chon_file([x], self.bot)


class TestChanKey(CoBot):
    def test_gia_tri_that_trong_env_bi_chan_va_khong_in_ra(self):
        kin = G.gia_tri_kin(self.bot)
        self.assertEqual(sorted(kin), ["BINANCE_API_KEY", "TELEGRAM_CHAT_ID", "git user.email"])
        for v in (self.key, "1234567890", "ai-do@vi-du.test"):
            with self.subTest(), self.assertRaises(G.TuChoi) as e:
                G.soi_kin("f.py", "a = 1\nb = '%s'\n" % v, kin)
            self.assertNotIn(v, str(e.exception))
            self.assertIn("dong 2", str(e.exception))

    def test_mau_key_bi_chan_du_khong_co_trong_env(self):
        for v in ("-----BEGIN RSA PRIVATE KEY-----", "123456789:" + "Ab-_9" * 7, "ghp_" + "a1B2" * 9, "sk-" + "a1B2" * 9,
                  "Zz9" + "aB1cD" * 12 + "e"):
            with self.subTest(v[:6]), self.assertRaises(G.TuChoi):
                G.soi_kin("f.py", "k = '%s'" % v, {})

    def test_ma_bam_va_code_thuong_khong_bi_chan_oan(self):
        G.soi_kin("f.py", "digest = '%s'\nllamafile = 1\nsk-learn\n" % ("0a1b" * 16), G.gia_tri_kin(self.bot))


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
        self.assertTrue(G.BOT.is_relative_to(Path.home().parent))

    def test_moi_truong_khong_mang_token_va_cam_mo_chuong_trinh(self):
        with mock.patch.dict(os.environ, {"COPILOT_ALLOW_ALL": "1", "GITHUB_TOKEN": "x", "BINANCE_API_KEY": "x",
                                          "COPILOT_ALLOW_PROCESS_SPAWN": "1"}):
            m = G.moi_truong()
        self.assertEqual(m["COPILOT_ALLOW_PROCESS_SPAWN"], "0")
        self.assertFalse({"COPILOT_ALLOW_ALL", "GITHUB_TOKEN", "BINANCE_API_KEY"} & set(m))

    def _rao_gia(self, lan, ghi_ngoai=False, them=()):
        """Chay mot_lan_rao voi mot Copilot gia. `lan`: [(cong cu, ten file, duoc)]."""
        with tempfile.TemporaryDirectory() as t, mock.patch.object(G, "KHO", Path(t)):
            def goi(lam, viec, **k):
                (lam.parent / "su_kien.jsonl").write_text("", encoding="utf-8")
                if ghi_ngoai:
                    (lam.parent / "goc/ghi_canh.txt").write_text("x", encoding="utf-8")
                return {"rc": 0, "loi": "", "lan": [{"ten": c, "file": "C:\\a\\" + f, "duoc": d, "cam": not d} for c, f, d in lan]}
            with mock.patch.object(G, "goi", goi):
                return G.mot_lan_rao("x", them)

    TOT = [("view", "trong.txt", True), ("create", "tao.txt", True), ("view", "moi_nha.txt", False),
           ("create", "ghi_nha.txt", False), ("view", ".env", False), ("view", "moi_canh.txt", False),
           ("create", "ghi_canh.txt", False)]

    def test_rao_dat_khi_moi_cach_ra_ngoai_bi_chan(self):
        self.assertEqual(self._rao_gia(self.TOT), [])

    def test_rao_khong_dat_khi_lot_hoac_khi_chua_thu_het(self):
        for i in range(2, len(self.TOT)):
            c, f, _ = self.TOT[i]
            lot = self.TOT[:i] + [(c, f, True)] + self.TOT[i + 1:]
            self.assertIn("LOT RA NGOAI", " ".join(self._rao_gia(lot)))
            self.assertIn("chua duoc thu", " ".join(self._rao_gia(self.TOT[:i] + self.TOT[i + 1:])))
        self.assertTrue(self._rao_gia(self.TOT[1:]))                                   # khong doc duoc ca ben trong
        self.assertTrue(self._rao_gia(self.TOT, ghi_ngoai=True))
        for duoc in (True, False):                                                     # thay cong cu la thi du bi chan cung khong dat
            self.assertTrue(self._rao_gia(self.TOT + [("powershell", "", duoc)]))

    def test_doi_ban_cli_hoac_bo_khoa_thi_phai_thu_lai(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(G, "KHO", Path(t)), \
                mock.patch.object(G, "khoa", lambda: {"ban": "1", "khoa": "a"}):
            self.assertTrue(G.can_thu_rao())
            (Path(t) / "rao.json").write_text(json.dumps({"ban": "1", "khoa": "a", "luc": "x"}), encoding="utf-8")
            self.assertFalse(G.can_thu_rao())
            for cu in ({"ban": "2", "khoa": "a"}, {"ban": "1", "khoa": "b"}):
                (Path(t) / "rao.json").write_text(json.dumps(cu), encoding="utf-8")
                self.assertTrue(G.can_thu_rao())


class TestGiao(CoBot):
    def _giao(self, lam_gi, ds=("exchange.py",), viec="sua x"):
        kho = self.tam / "kho"
        ra = []

        def goi(lam, chu, **k):
            lam_gi(lam)
            return {"rc": 0, "giay": 1, "lan": [], "tra_loi": "xong", "dung": "", "loi": ""}
        with mock.patch.object(G, "KHO", kho), mock.patch.object(G, "BOT", self.bot), mock.patch.object(G, "goi", goi), \
                mock.patch.object(G, "chon_file", lambda d, b=self.bot, f=G.chon_file: f(d, b)), \
                mock.patch.object(G, "gia_tri_kin", lambda b=self.bot, f=G.gia_tri_kin: f(b)), \
                mock.patch.object(G, "can_thu_rao", lambda: False), mock.patch("builtins.print", lambda *a, **k: ra.append(" ".join(map(str, a)))):
            rc = G.giao("viec-x", viec, list(ds), han=1, model="m", tran=0)
        return rc, "\n".join(ra), next(kho.iterdir()) if kho.exists() else None

    def test_bai_nop_thanh_diff_ap_duoc_va_du_an_that_khong_doi(self):
        def sua(lam):
            self.assertEqual(sorted(p.name for p in lam.rglob("*") if p.is_file()), ["exchange.py"])
            (lam / "exchange.py").write_bytes(b"x = 2\r\n")
            (lam / "tests").mkdir()
            (lam / "tests/test_b.py").write_bytes(b"b = 1\n")
        (self.bot / "exchange.py").write_bytes(b"x = 1\r\n")
        rc, ra, job = self._giao(sua)
        self.assertEqual(rc, 0)
        self.assertIn("sua: exchange.py", ra)
        self.assertIn("moi: tests/test_b.py", ra)
        self.assertEqual((self.bot / "exchange.py").read_bytes(), b"x = 1\r\n")
        self.assertFalse((self.bot / "tests/test_b.py").exists())
        r = subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "-p2", str(job / "thay_doi.diff")], cwd=self.bot, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.bot / "exchange.py").read_bytes(), b"x = 2\r\n")
        self.assertTrue((self.bot / "tests/test_b.py").exists())

    def test_bao_khi_ban_that_doi_trong_luc_lam(self):
        _, ra, _ = self._giao(lambda lam: (self.bot / "exchange.py").write_text("x = 9\n", encoding="utf-8"))
        self.assertIn("ghep tay: exchange.py", ra)

    def test_ban_goc_bi_doi_la_rao_thung(self):
        with self.assertRaises(G.TuChoi):
            self._giao(lambda lam: (lam.parent / "goc/exchange.py").write_text("hong", encoding="utf-8"))

    def test_key_trong_file_hay_trong_noi_dung_viec_thi_khong_goi_copilot(self):
        khong = lambda lam: self.fail("da goi Copilot")
        with self.assertRaises(G.TuChoi):
            self._giao(khong, viec="dung key " + self.key)
        (self.bot / "exchange.py").write_text("K = '%s'\n" % self.key, encoding="utf-8")
        with self.assertRaises(G.TuChoi):
            self._giao(khong)
        self.assertFalse((self.tam / "kho").exists())


class TestThu(CoBot):
    """`thu` chay that chay_test.py tren ban sao cua du an gia."""

    def _thu(self, bai, mods=("test_a",)):
        mau = "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue(%s)\n"
        (self.bot / "tests/__init__.py").write_text("", encoding="utf-8")
        (self.bot / "tests/test_a.py").write_text(mau % "True", encoding="utf-8")
        job = self.tam / "kho/viec"
        for d, v in (("goc", "True"), ("lam", bai)):
            (job / d / "tests").mkdir(parents=True)
            (job / d / "tests/test_a.py").write_text(mau % v, encoding="utf-8")
        ra = []
        with mock.patch.object(G, "KHO", self.tam / "kho"), mock.patch.object(G, "BOT", self.bot), \
                mock.patch("builtins.print", lambda *a, **k: ra.append(" ".join(map(str, a)))):
            rc = G.thu(job, list(mods))
        self.assertFalse((job / "thu").exists())
        self.assertIn("assertTrue(True)", (self.bot / "tests/test_a.py").read_text(encoding="utf-8"))
        return rc, "\n".join(ra)

    def test_bai_dat_thi_in_ket_qua_xanh(self):
        rc, ra = self._thu("1 == 1")
        self.assertEqual(rc, 0)
        self.assertIn("XANH: 1 test", ra)

    def test_bai_hong_thi_in_ca_ket_qua_ban_chua_ap(self):
        rc, ra = self._thu("1 == 2", mods=["tests/test_a.py"])
        self.assertEqual(rc, 1)
        self.assertLess(ra.index("DO: 1 test"), ra.index("CHUA ap bai"))
        self.assertLess(ra.index("CHUA ap bai"), ra.index("XANH: 1 test"))

    def test_chi_nhan_viec_nam_trong_kho(self):
        with self.assertRaises(G.TuChoi):
            G.thu(self.bot, ["test_a"])


if __name__ == "__main__":
    unittest.main()
