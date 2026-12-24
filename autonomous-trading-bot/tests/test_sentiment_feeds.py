"""Bo loc tin tuc phai doc DU nguon, cham dung tin va KHONG treo vong bao ve SL/TP.

(24/12/2026, B-096) Do that tren TESTNET: news.un.org luc nhanh luc treo ~15s, an het ngan sach
chung cua vong doc lan luot, nen moi lan bot doc duoc mot tap nguon khac nhau va diem nhay theo:
dem 23-24/12 bo loc doi huong chan 21 lan trong 8 gio (LONG 362 luot, SHORT 147 luot).

(02/10) 1 lan doc tin tung treo ~160s ngay trong `bot._monitor`: moi duong doc o day phai co han.
Khong test nao goi mang.
"""
from __future__ import annotations

import logging
import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sentiment as sm

A, B, C = "https://a.test/rss", "https://b.test/rss", "https://c.test/rss"
logging.getLogger("sentiment").addHandler(logging.NullHandler())   # khong in log ra man hinh test
GOOD = "Bitcoin rally continues as adoption grows, great success"
BAD = "Terrible disaster: hundreds killed in horrible attack"


def rss(*titles, date="Thu, 24 Dec 2026 00:00:00 GMT") -> bytes:
    items = "".join(f"<item><title>{t}</title><pubDate>{date}</pubDate></item>" for t in titles)
    return f'<?xml version="1.0"?><rss version="2.0"><channel>{items}</channel></rss>'.encode()


class Net:
    """Mang gia: {url: bytes | so ma HTTP | Exception | callable}. Dem so lan goi tung nguon."""

    def __init__(self, **pages):
        self.pages = {{"a": A, "b": B, "c": C}[k]: v for k, v in pages.items()}
        self.calls: list = []

    def get(self, url, *, timeout, headers):
        if timeout <= 0:                       # `requests` that cung tu choi timeout <= 0
            raise ValueError("timeout <= 0")
        self.calls.append(url)
        self.headers = headers
        page = self.pages[url]
        if callable(page):
            page = page()
        if isinstance(page, Exception):
            raise page
        r = requests.Response()
        r.status_code = page if isinstance(page, int) else 200
        r._content = b"" if isinstance(page, int) else page
        return r


class Base(unittest.TestCase):
    def use(self, net: Net) -> Net:
        p = mock.patch.object(sm.requests, "get", net.get)
        p.start()
        self.addCleanup(p.stop)
        return net

    def clock(self, t: float = 1_798_070_400.0):          # 24/12/2026 00:00 UTC
        """Dong ho gia cho `SentimentCache` (time.monotonic cua `fetch_rss` van la that)."""
        c = SimpleNamespace(now=t)
        p = mock.patch.object(sm.time, "time", lambda: c.now)
        p.start()
        self.addCleanup(p.stop)
        return c


class TestDocSongSong(Base):
    def test_mot_nguon_treo_khong_lam_mat_nguon_phia_sau(self):
        """Dung loi that: nguon DUNG TRUOC treo thi nguon dung sau van phai duoc doc."""
        stop = threading.Event()
        self.addCleanup(stop.set)
        self.use(Net(a=lambda: stop.wait(20) and rss("x"), b=rss(GOOD), c=rss(BAD)))
        truoc, t0 = set(threading.enumerate()), time.monotonic()
        ok, loi = sm.fetch_rss([A, B, C], budget_sec=1)
        self.assertLess(time.monotonic() - t0, 3.0, "khong duoc cho nguon treo")
        self.assertEqual(sorted(ok), [B, C])
        self.assertEqual(loi, {A: "qua 1s"})
        con_treo = set(threading.enumerate()) - truoc
        self.assertEqual([t.daemon for t in con_treo], [True],
                         "luong con treo khong duoc giu tien trinh lai luc bot thoat")

    def test_cac_nguon_duoc_doc_cung_luc(self):
        """3 nguon cung phai CHO NHAU moi tra loi: doc lan luot thi khong bao gio xong."""
        barrier = threading.Barrier(3)
        page = lambda: (barrier.wait(5), rss(GOOD))[1]     # noqa: E731
        self.use(Net(a=page, b=page, c=page))
        ok, loi = sm.fetch_rss([A, B, C], budget_sec=5)
        self.assertEqual((sorted(ok), loi), ([A, B, C], {}))

    def test_ly_do_hong_doc_duoc(self):
        self.use(Net(a=404, b=requests.ReadTimeout("x"), c=b"<html>Security Checkpoint</html>"))
        ok, loi = sm.fetch_rss([A, B, C], budget_sec=5)
        self.assertEqual(ok, {})
        self.assertEqual(loi, {A: "HTTP 404", B: "ReadTimeout", C: "khong co tin"})

    def test_ngan_sach_0_van_doc_nhung_khong_vo_han(self):
        stop = threading.Event()
        self.addCleanup(stop.set)
        self.use(Net(a=lambda: stop.wait(20) and rss("x"), b=rss(GOOD)))
        t0 = time.monotonic()
        ok, _ = sm.fetch_rss([A, B], budget_sec=0)
        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertEqual(list(ok), [B])

    def test_khong_doi_timeout_chung_cua_tien_trinh(self):
        """Ban cu dat `socket.setdefaulttimeout` trong luc doc: luong khac (hoi dong) bi lay."""
        thay = []
        self.use(Net(a=lambda: (thay.append(socket.getdefaulttimeout()), rss(GOOD))[1]))
        truoc = socket.getdefaulttimeout()
        sm.fetch_rss([A], budget_sec=1)
        self.assertEqual((thay, socket.getdefaulttimeout()), ([truoc], truoc))

    def test_doc_dung_tieu_de_tom_tat_va_gio_dang(self):
        doc = (b'<?xml version="1.0"?><rss version="2.0"><channel><item><title>T</title>'
               b'<description>&lt;b&gt;tom&lt;/b&gt; tat</description>'
               b'<pubDate>Thu, 24 Dec 2026 00:00:00 GMT</pubDate></item>'
               b'<item><title>Khong gio</title></item></channel></rss>')
        net = self.use(Net(a=doc))
        ok, _ = sm.fetch_rss([A], budget_sec=5)
        self.assertIn("feedparser", net.headers["User-Agent"])
        self.assertEqual([p for _, p in ok[A]], [1_798_070_400.0, None])
        self.assertEqual(" ".join(ok[A][0][0].split()), "T. tom tat")

    def test_chi_lay_8_tin_dau_moi_nguon(self):
        self.use(Net(a=rss(*[f"tin {i}" for i in range(20)])))
        ok, _ = sm.fetch_rss([A], budget_sec=5)
        self.assertEqual(len(ok[A]), 8)


class TestTrongSo(unittest.TestCase):
    def test_tin_cu_nhe_dan(self):
        now = 1_000_000.0
        self.assertEqual(sm._weight(now, now), 1.0)
        self.assertEqual(sm._weight(now - 6 * 3600, now), 0.5)
        self.assertEqual(sm._weight(now - 30 * 86400, now), 0.15)
        self.assertEqual(sm._weight(now + 3600, now), 1.0, "gio dang o tuong lai = tin moi")
        self.assertEqual(sm._weight(None, now), 0.7)


class TestCapNhat(Base):
    def test_tin_moi_duoc_dung_ngay_chu_ky_sau(self):
        clk = self.clock()
        net = self.use(Net(a=rss(GOOD)))
        c = sm.SentimentCache(ttl_sec=120, feeds=[A])
        self.assertGreater(c.get().score, 0.5)
        net.pages[A] = rss(BAD)
        clk.now += 60
        self.assertGreater(c.get().score, 0.5, "chua het chu ky: khong goi mang lai")
        self.assertEqual(len(net.calls), 1)
        clk.now += 61
        self.assertLess(c.get().score, -0.5)


class TestNguonTrucTrac(Base):
    """Mot nguon loi khong duoc lam diem nhay qua nguong chan lenh (+-0.08)."""

    def test_nguon_vua_loi_van_dung_tin_da_doc(self):
        clk = self.clock()
        net = self.use(Net(a=rss(GOOD), b=rss(BAD)))
        c = sm.SentimentCache(ttl_sec=120, feeds=[A, B])
        truoc = c.get()
        net.pages[B] = 429
        clk.now += 180
        sau = c.get()
        self.assertEqual((sau.n_articles, sau.score), (2, truoc.score))

    def test_tin_giu_lai_het_han_sau_6_gio(self):
        clk = self.clock()
        net = self.use(Net(a=rss(GOOD), b=rss(BAD)))
        c = sm.SentimentCache(ttl_sec=120, feeds=[A, B])
        c.get()
        net.pages[B] = 429
        clk.now += sm.KEEP_SEC + 60
        r = c.get()
        self.assertEqual(r.n_articles, 1)
        self.assertGreater(r.score, 0.5, "chi con tin tot cua nguon A")

    def test_nguon_loi_nghi_lau_dan_roi_tu_quay_lai(self):
        clk = self.clock()
        net = self.use(Net(a=rss(GOOD), b=404))
        c = sm.SentimentCache(ttl_sec=60, feeds=[A, B])
        hoi_b = []
        for _ in range(8 * 60):                            # 8 gio, moi phut hoi 1 lan
            net.calls.clear()
            c.get()
            if B in net.calls:
                hoi_b.append(clk.now)
            clk.now += 60
        nghi = [round((y - x) / 60) for x, y in zip(hoi_b, hoi_b[1:])]
        self.assertEqual(nghi[:7], [10, 20, 30, 40, 50, 60, 60])
        net.pages[B] = rss(BAD)
        clk.now += 3600
        self.assertEqual(c.get().n_articles, 2, "nguon song lai thi phai dung lai ngay")
        self.assertEqual(c._feeds[B].fails, 0)

    def test_mat_mang_toan_bo_thi_thu_lai_ngay_luot_sau(self):
        """Loi o phia MINH (khong nguon nao doc duoc) thi khong phat nguon nao nghi 10 phut."""
        clk = self.clock()
        net = self.use(Net(a=requests.ConnectionError("x"), b=requests.ConnectionError("x")))
        c = sm.SentimentCache(ttl_sec=120, feeds=[A, B])
        c.get()
        net.pages = {A: rss(GOOD), B: rss(BAD)}
        clk.now += 121
        self.assertEqual(c.get().n_articles, 2)

    def test_mat_mang_khong_doc_lai_cho_tung_vi_the(self):
        """`_monitor` goi get() cho TUNG vi the: hong thi chi duoc cho MOT lan moi chu ky."""
        self.clock()
        net = self.use(Net(a=requests.ConnectionError("x")))
        c = sm.SentimentCache(ttl_sec=120, feeds=[A])
        for _ in range(4):
            c.get()
        self.assertEqual(len(net.calls), 1)

    def test_mat_mang_giu_diem_cu(self):
        clk = self.clock()
        net = self.use(Net(a=rss(GOOD)))
        c = sm.SentimentCache(ttl_sec=120, feeds=[A])
        cu = c.get().score
        net.pages[A] = requests.ConnectionError("x")
        clk.now += 10 * 3600
        with self.assertLogs("sentiment", "WARNING") as lg:
            self.assertEqual(c.get().score, cu)
        self.assertIn("khong doc duoc nguon nao", lg.output[0])

    def test_thu_tu_tin_theo_danh_sach_nguon(self):
        """`headlines[:10]` nuoi `news_features`: phai theo thu tu nguon, khong theo ai xong truoc."""
        self.clock()
        self.use(Net(a=lambda: (time.sleep(0.2), rss("tin A"))[1], b=rss("tin B")))
        r = sm.SentimentCache(ttl_sec=1, feeds=[A, B]).get()
        self.assertEqual([h[:5] for h in r.headlines], ["tin A", "tin B"])


class TestThayDuoc(Base):
    """Loi nay nam im nhieu tuan vi khong dong log nao noi bot doc duoc may nguon."""

    def test_log_ghi_diem_so_nguon_va_nguon_hong(self):
        clk = self.clock()
        net = self.use(Net(a=rss(GOOD), b=404))
        c = sm.SentimentCache(ttl_sec=120, feeds=[A, B])
        with self.assertLogs("sentiment", "INFO") as lg:
            c.get()
            clk.now += 180
            c.get()
            net.pages[B] = rss(BAD)
            clk.now += 600
            c.get()
        muc = [r.levelno for r in lg.records]
        self.assertEqual(muc, [logging.WARNING, logging.INFO, logging.INFO],
                         "chi canh bao khi danh sach hong THAY DOI")
        self.assertIn("1/2 nguon", lg.output[0])
        self.assertIn("b.test/rss (HTTP 404)", lg.output[0])
        self.assertIn("b.test/rss (HTTP 404)", lg.output[1])
        self.assertIn("2/2 nguon", lg.output[2])
        self.assertNotIn("hong", lg.output[2])

    def test_co_gio_doc_tin_cho_freshness(self):
        """`turbo_demo` tinh tuoi tin tu `senti.ts`; truoc day truong nay khong ton tai."""
        clk = self.clock()
        net = self.use(Net(a=rss(GOOD)))
        c = sm.SentimentCache(ttl_sec=120, feeds=[A])
        t0 = clk.now
        self.assertEqual(c.get().ts, t0)
        net.pages[A] = 429
        clk.now += 3600
        self.assertEqual(c.get().ts, t0, "doc hong thi tin van la tin cua 1 gio truoc")


class TestTinKhanCap(unittest.TestCase):
    def test_chu_chua_war_khong_phai_tin_chien_tranh(self):
        """Tieu de that 24/12: Warsh la chu tich FED."""
        for h in ("Fate of Fed's rate-projection chart uncertain as Warsh retools public communication",
                  "Ethereum devs back PQ Orbit: faster rewards for validators",
                  "Consumer Price Index, New York-Newark-Jersey City",
                  "Malaysia's Anwar survives Barisan Nasional exit",
                  "ICC judges unseal arrest warrants",
                  "Analyst warned of a move toward lower prices",
                  "New couple buys coupon bonds"):
            self.assertFalse(sm.score_text(h)[1], h)

    def test_tin_chien_tranh_that_van_bi_ep_xuong(self):
        for h in ("Iran war live: Houthi drones target Riyadh", "US warships enter the Gulf",
                  "Two wars at once", "Wartime economy", "Coup attempt reported",
                  "Missiles hit the port", "Terrorist cell found", "Company defaults on debt",
                  "Fed on track for 2027 rate hikes", "Recessionary signals", "Nuclear talks end"):
            s, urgent = sm.score_text(h)
            self.assertTrue(urgent, h)
            self.assertLessEqual(s, -0.3, h)


class TestDanhSachNguon(unittest.TestCase):
    def test_khong_con_nguon_da_biet_la_chet(self):
        """Nguon khong bao gio tra tin chi lam bot cho; them lai thi phai do truoc."""
        for host in ("imf.org", "coinglass.com", "glassnode.com", "forexfactory.com"):
            self.assertFalse([u for u in sm.DEFAULT_RSS if host in u], host)
        self.assertIn("https://www.tradingview.com/feed/?stream=crypto", sm.DEFAULT_RSS)

    def test_khong_con_cho_gdelt_trong_vong_lap(self):
        """GDELT tra 429 sau 18-35s: moi lan doc tin tung mat them toi 12s ma khong duoc tin nao."""
        with mock.patch.object(sm, "fetch_rss", return_value=({}, {})), \
                mock.patch.object(sm.requests, "get") as g:
            sm.SentimentCache(feeds=[A]).get()
        g.assert_not_called()


if __name__ == "__main__":
    unittest.main()
