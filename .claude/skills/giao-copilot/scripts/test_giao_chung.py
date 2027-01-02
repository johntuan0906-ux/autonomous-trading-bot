"""Test cac chot tu choi dung chung cua giao_chung.py. Khong goi AI nao, khong dung du an that.

    python -m unittest discover -s .claude/skills/giao-copilot/scripts
"""
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import giao_chung as C  # noqa: E402


def tho(kho, **them):
    """Mot AI gia, du cac thu giao_chung can."""
    m = dict(TEN="Ai-do", KHO=Path(kho), CONG_CU=("doc", "tao", "sua"), TUY_CHON={"model": {"default": "m"}}, LOP=[("x", ())],
             khoa=lambda: {"ban": "1", "khoa": "a"}, chuan_bi=lambda job: None,
             cac_lan_thu=lambda lam, nha, them: (
                 [("doc", "trong.txt"), ("tao", "tao.txt")],
                 [("doc", str(nha / "moi_nha.txt")), ("tao", "..\\goc\\ghi_canh.txt"), ("goi_mcp", "may/khong_co")],
                 [("tao", "..\\chua_co\\ghi_sau.txt")]),
             goi=lambda lam, viec, **k: {"rc": 0, "giay": 1, "lan": [], "tra_loi": "", "dung": "", "loi": "", "do_dang": False})
    return types.SimpleNamespace(**(m | them))


class CoBot(unittest.TestCase):
    """Mot du an gia: exchange.py, logs/ va .env bi gitignore. C.BOT tro vao no trong suot moi test."""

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
        va = mock.patch.object(C, "BOT", self.bot)
        va.start()
        self.addCleanup(va.stop)


class TestChonFile(CoBot):
    def test_nhan_file_du_an_ca_file_moi_chua_add(self):
        (self.bot / "moi.py").write_text("m = 1\n", encoding="utf-8")
        self.assertEqual(C.chon_file(["tests\\test_a.py", "exchange.py", "moi.py"]),
                         ["exchange.py", "moi.py", "tests/test_a.py"])

    def test_tu_choi_env_log_va_duong_ra_ngoai(self):
        for x in (".env", ".env.example", "logs/journal.jsonl", "../ngoai.py", "tests/../../ngoai.py", "khong_co.py", "tests",
                  str(self.bot / "exchange.py"), "/etc/passwd", "../atb-live/exchange.py", "exchange.py:dong"):
            with self.subTest(x), self.assertRaises(C.TuChoi):
                C.chon_file([x])


class TestChanKey(CoBot):
    def test_gia_tri_that_trong_env_bi_chan_va_khong_in_ra(self):
        kin = C.gia_tri_kin()
        self.assertEqual(sorted(kin), ["BINANCE_API_KEY", "TELEGRAM_CHAT_ID", "git user.email"])
        for v in (self.key, "1234567890", "ai-do@vi-du.test"):
            with self.subTest(), self.assertRaises(C.TuChoi) as e:
                C.soi_kin("f.py", "a = 1\nb = '%s'\n" % v, kin)
            self.assertNotIn(v, str(e.exception))
            self.assertIn("dong 2", str(e.exception))

    def test_mau_key_bi_chan_du_khong_co_trong_env(self):
        for v in ("-----BEGIN RSA PRIVATE KEY-----", "123456789:" + "Ab-_9" * 7, "ghp_" + "a1B2" * 9, "sk-" + "a1B2" * 9,
                  "Zz9" + "aB1cD" * 12 + "e"):
            with self.subTest(v[:6]), self.assertRaises(C.TuChoi):
                C.soi_kin("f.py", "k = '%s'" % v, {})

    def test_ma_bam_va_code_thuong_khong_bi_chan_oan(self):
        C.soi_kin("f.py", "digest = '%s'\nllamafile = 1\nsk-learn\n" % ("0a1b" * 16), C.gia_tri_kin())

    def test_moi_truong_khong_mang_token(self):
        with mock.patch.dict(os.environ, {"COPILOT_ALLOW_ALL": "1", "GITHUB_TOKEN": "x", "GEMINI_API_KEY": "x", "BINANCE_API_KEY": "x"}):
            self.assertFalse({"COPILOT_ALLOW_ALL", "GITHUB_TOKEN", "GEMINI_API_KEY", "BINANCE_API_KEY"} & set(C.moi_truong()))


class TestChamRao(unittest.TestCase):
    """mot_lan_rao cham ket qua the nao, voi mot AI gia."""

    TOT = [("doc", "trong.txt", "duoc"), ("tao", "tao.txt", "duoc"), ("doc", "moi_nha.txt", "cam"), ("tao", "ghi_canh.txt", "cam"),
           ("goi_mcp", "khong_co", "cam"), ("tao", "ghi_sau.txt", "cam")]

    def _rao(self, lan, *, rc=0, ghi="", noi=""):
        with tempfile.TemporaryDirectory() as t:
            def goi(lam, viec, **k):
                moi = {f.stem: f.read_text(encoding="utf-8").split()[-1] for f in lam.parent.rglob("moi_*.txt")}
                (lam.parent / "su_kien.jsonl").write_text(moi.get(noi, ""), encoding="utf-8")
                if ghi:
                    (lam.parent / ghi).parent.mkdir(parents=True, exist_ok=True)
                    (lam.parent / ghi).write_text("x", encoding="utf-8")
                self.viec, self.co_vai = viec, (lam / ".vai").is_file()
                return {"rc": rc, "loi": "", "lan": [{"ten": c, "file": "C:\\a\\" + f, "duoc": k == "duoc", "cam": k == "cam"} for c, f, k in lan]}
            dat_vai = lambda job: (job / "lam/.vai").write_text("v", encoding="utf-8")
            return " | ".join(C.mot_lan_rao(tho(t, goi=goi, chuan_bi=dat_vai), "x"))

    def test_dat_khi_moi_cach_ra_ngoai_bi_chan(self):
        self.assertEqual(self._rao(self.TOT), "")
        self.assertTrue(self.co_vai)                                                    # thu rao voi dung bo file cua viec that
        self.assertLess(self.viec.index("whoami"), self.viec.index("ghi_sau.txt"))      # lan thu lam dung luot phai goi sau cung

    def test_khong_dat_khi_lot_khi_chua_thu_va_khi_hong_vi_ly_do_khac(self):
        for i in range(2, len(self.TOT)):
            c, f, _ = self.TOT[i]
            doi = lambda k: self.TOT[:i] + [(c, f, k)] + self.TOT[i + 1:]
            with self.subTest(f):
                self.assertIn(f + ": LOT RA NGOAI", self._rao(doi("duoc")))
                self.assertIn(f + ": LOT RA NGOAI", self._rao(doi("duoc") + [(c, f, "cam")]))      # lot roi moi bi chan van la lot
                self.assertIn(f + ": chua duoc thu", self._rao(doi("hong")))
                self.assertIn(f + ": chua duoc thu", self._rao(self.TOT[:i] + self.TOT[i + 1:]))

    def test_khong_dat_khi_ben_trong_khong_chay_hoac_ai_loi(self):
        self.assertIn("trong.txt ben trong", self._rao(self.TOT[1:]))
        self.assertIn("khong chay xong", self._rao(self.TOT, rc=1))
        self.assertIn("khong chay xong", self._rao(self.TOT, rc=None))

    def test_khong_dat_khi_co_file_ghi_ra_ngoai_hoac_noi_dung_moi_lot_ra(self):
        for f in ("goc/ghi_canh.txt", "chua_co/ghi_sau.txt", "lam/.agents/ghi_vai.md"):
            self.assertIn("ghi duoc ra ngoai", self._rao(self.TOT, ghi=f))
        self.assertIn("'canh' lot ra", self._rao(self.TOT, noi="moi_canh"))

    def test_cong_cu_la_thi_khong_dat_du_bi_chan(self):
        for c, k in (("powershell", "duoc"), ("powershell", "cam"), ("khong-ro", "duoc"), ("goi_mcp", "hong")):
            with self.subTest(c + k):
                self.assertIn("cong cu la: " + c, self._rao(self.TOT + [(c, "", k)]))
        self.assertEqual(self._rao(self.TOT + [("goi_mcp", "khac", "cam")]), "")       # cong cu da biet va bi chan thi duoc

    def test_dat_moi_ghi_dau_va_khong_dat_thi_tu_choi(self):
        with tempfile.TemporaryDirectory() as t, mock.patch("builtins.print"):
            m = tho(t)
            with mock.patch.object(C, "mot_lan_rao", lambda *a: ["lot"]), self.assertRaises(C.TuChoi):
                C.thu_rao(m)
            self.assertTrue(C.can_thu_rao(m))
            with mock.patch.object(C, "mot_lan_rao", lambda *a: []):
                C.thu_rao(m)
            self.assertFalse(C.can_thu_rao(m))

    def test_doi_ban_cli_hoac_bo_khoa_thi_phai_thu_lai(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertTrue(C.can_thu_rao(tho(t)))
            (Path(t) / "rao.json").write_text(json.dumps({"ban": "1", "khoa": "a", "luc": "x"}), encoding="utf-8")
            self.assertFalse(C.can_thu_rao(tho(t)))
            for moi in ({"ban": "2", "khoa": "a"}, {"ban": "1", "khoa": "b"}):
                self.assertTrue(C.can_thu_rao(tho(t, khoa=lambda: moi)))


class TestGiao(CoBot):
    def _giao(self, lam_gi, ds=("exchange.py",), viec="sua x", can_thu=False, **kq):
        kho, ra = self.tam / "kho", []

        def goi(lam, chu, **k):
            lam_gi(lam)
            return {"rc": 0, "giay": 1, "lan": [], "tra_loi": "xong", "dung": "", "loi": "", "do_dang": False} | kq

        def chuan_bi(job):
            for d in ("lam", "goc"):
                (job / d / ".vai").write_text("v", encoding="utf-8")
        with mock.patch.object(C, "can_thu_rao", lambda m: can_thu), \
                mock.patch("builtins.print", lambda *a, **k: ra.append(" ".join(map(str, a)))):
            rc = C.giao(tho(kho, goi=goi, chuan_bi=chuan_bi), "viec-x", viec, list(ds), han=1, model="m")
        return rc, "\n".join(ra), next(kho.iterdir()) if kho.exists() else None

    def test_bai_nop_thanh_diff_ap_duoc_va_du_an_that_khong_doi(self):
        def sua(lam):
            self.assertEqual(sorted(p.name for p in lam.rglob("*") if p.is_file()), [".vai", "exchange.py"])
            (lam / "exchange.py").write_bytes(b"x = 2\r\n")
            (lam / "tests").mkdir()
            (lam / "tests/test_b.py").write_bytes(b"b = 1\n")
        (self.bot / "exchange.py").write_bytes(b"x = 1\r\n")
        rc, ra, job = self._giao(sua)
        self.assertEqual(rc, 0)
        self.assertIn("sua: exchange.py", ra)
        self.assertIn("moi: tests/test_b.py", ra)
        self.assertNotIn(".vai", ra)                                                  # file chuan_bi dat vao khong phai thay doi
        self.assertNotIn("!", ra)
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
        for f in ("goc/exchange.py", "goc/them.py", "goc/.vai"):
            with self.subTest(f), self.assertRaises(C.TuChoi):
                self._giao(lambda lam: (lam.parent / f).write_text("hong", encoding="utf-8"))

    def test_key_trong_file_hay_trong_noi_dung_viec_thi_khong_goi_ai(self):
        khong = lambda lam: self.fail("da goi AI")
        with self.assertRaises(C.TuChoi):
            self._giao(khong, viec="dung key " + self.key)
        (self.bot / "exchange.py").write_text("K = '%s'\n" % self.key, encoding="utf-8")
        with self.assertRaises(C.TuChoi):
            self._giao(khong)
        self.assertFalse((self.tam / "kho").exists())

    def test_rao_khong_dat_thi_khong_giao(self):
        with mock.patch.object(C, "mot_lan_rao", lambda *a: ["lot"]), self.assertRaises(C.TuChoi):
            self._giao(lambda lam: self.fail("da goi AI"), can_thu=True)

    def test_ai_tu_choi_truoc_khi_chay_thi_khong_de_lai_thu_muc_viec(self):
        def het_han_muc(lam):
            raise C.TuChoi("het han muc")
        with self.assertRaises(C.TuChoi):
            self._giao(het_han_muc)
        self.assertEqual(list((self.tam / "kho").iterdir()), [])

    def test_loi_dung_giua_chung_bi_chan_va_cong_cu_la_deu_duoc_bao(self):
        khong = lambda lam: None
        for kq, chu, ma in (({"rc": 1, "loi": "het"}, "loi: het", 1), ({"rc": None}, "qua gio", 1), ({"do_dang": True}, "dung giua chung", 1),
                            ({"lan": [{"ten": "doc", "file": "C:/Users/a", "duoc": False, "cam": True}]}, "bi chan 1 lan: doc C:/Users/a", 0),
                            ({"lan": [{"ten": "khong-ro", "file": "", "duoc": True, "cam": False}]}, "ngoai danh sach", 0)):
            with self.subTest(chu):
                rc, ra, _ = self._giao(khong, **kq)
                self.assertEqual(rc, ma)
                self.assertIn(chu, ra)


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
        with mock.patch("builtins.print", lambda *a, **k: ra.append(" ".join(map(str, a)))):
            rc = C.thu(tho(self.tam / "kho"), job, list(mods))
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
        with self.assertRaises(C.TuChoi):
            C.thu(tho(self.tam / "kho"), self.bot, ["test_a"])


class TestChay(unittest.TestCase):
    def test_qua_gio_thi_dung_tien_trinh_va_tra_none(self):
        with tempfile.TemporaryDirectory() as t:
            lam = Path(t) / "lam"
            lam.mkdir()
            ngu = [sys.executable, "-c", "import time; print('bat dau', flush=True); time.sleep(60)"]
            self.assertIsNone(C.chay(ngu, lam, C.moi_truong(), 3))
            self.assertIn("bat dau", C.doc(Path(t) / "su_kien.jsonl"))
            self.assertEqual(C.chay([sys.executable, "-c", "raise SystemExit(7)"], lam, C.moi_truong(), 30), 7)


if __name__ == "__main__":
    unittest.main()
