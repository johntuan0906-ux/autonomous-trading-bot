# -*- coding: utf-8 -*-
"""Test `tools/watch_regress.py` — theo doi TAI PHAT lop loi da va + tien trinh.

Yeu cau cot loi (20/10): sau khi va B-023 (`-2022`), cau hoi "no co tai xuat hien khong"
phai duoc MAY tra loi. Vi vay phep dem PHAI loc theo MOC THOI GIAN da va (khong dem lai
lich su cu), va phai bat duoc: supervisor/con con da CHET (du file nhip tim con do),
nhip tim cu, kill-switch, cong tam dung.
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import ops_queue as OQ            # noqa: E402
import watch_regress as WR        # noqa: E402


def _ts(text: str) -> float:
    return time.mktime(time.strptime(text, "%Y-%m-%d %H:%M:%S"))


class TestParseTs(unittest.TestCase):
    def test_doc_duoc_timestamp(self):
        self.assertEqual(WR.parse_ts("2026-10-20 10:00:00 WARNING x"),
                         _ts("2026-10-20 10:00:00"))

    def test_dong_khong_co_timestamp(self):
        self.assertIsNone(WR.parse_ts("[supervisor] turbo start #1"))
        self.assertIsNone(WR.parse_ts(""))


class TestScanText(unittest.TestCase):
    """Chi dem dong SAU moc da va — day la ca co che 'bang chung kiem chung duoc'."""

    LINES = ["2026-10-20 09:00:00 WARNING close A failed: -2022",
             "2026-10-20 10:30:00 WARNING close B failed: -2022",
             "2026-10-20 10:31:00 INFO CLOSE C: da dong (khong co ma loi)",
             "2026-10-20 10:32:00 WARNING monitor D failed: -2022"]

    def test_chi_dem_sau_moc(self):
        s = WR.scan_text(self.LINES, "-2022", since=_ts("2026-10-20 10:00:00"))
        self.assertEqual(s["n"], 2)
        self.assertEqual(s["first_ts"], _ts("2026-10-20 10:30:00"))
        self.assertEqual(s["last_ts"], _ts("2026-10-20 10:32:00"))
        self.assertIn("close B", s["sample"][0])

    def test_khong_co_moc_thi_dem_het(self):
        self.assertEqual(WR.scan_text(self.LINES, "-2022")["n"], 3)

    def test_until_gioi_han_cua_so(self):
        s = WR.scan_text(self.LINES, "-2022", until=_ts("2026-10-20 10:31:00"))
        self.assertEqual(s["n"], 2)

    def test_dong_khong_timestamp_bi_bo_qua(self):
        self.assertEqual(WR.scan_text(["-2022 rac khong timestamp"], "-2022")["n"], 0)

    def test_dong_INFO_THANH_CONG_khong_bi_tinh_la_tai_phat(self):
        """Mau phai la `"code":-2022` (JSON loi cua san), khong phai `-2022` tran.

        Do that 20/10: de mau `-2022` ⇒ tu bao dong gia moi lan bot dong lenh DUNG
        (dong INFO `... san tu choi reduceOnly (-2022) -> da dong bang qty THAT ...`).
        """
        pat = [s["pattern"] for s in WR.SIGNATURES if s["code"] == "B-023"][0]
        self.assertIn('"code":-2022', pat)
        line_ok = ('2026-10-20 12:09:36 INFO CLOSE CKB/USDT:USDT: san tu choi '
                   '`reduceOnly` (-2022) -> da dong bang qty THAT cua san (125000.0)')
        line_err = '2026-10-20 12:09:36 WARNING close X failed: binance {"code":-2022,"msg":"ReduceOnly Order is rejected."}'
        self.assertEqual(WR.scan_text([line_ok], pat)["n"], 0,
                         "dong INFO thanh cong KHONG duoc tinh la tai phat")
        self.assertEqual(WR.scan_text([line_err], pat)["n"], 1)


class TestHealth(unittest.TestCase):
    def _rep(self, **kw) -> dict:
        d = {"name": "LIVE", "pid": 100, "supervisor_pid": 200, "hb_age_s": 30.0,
             "kill_tripped": False}
        d.update(kw)
        return d

    def test_khoe_thi_khong_co_van_de(self):
        self.assertEqual(WR.health("LIVE", self._rep(), pids={100, 200}), [])

    def test_supervisor_khong_con_chay(self):
        bad = WR.health("LIVE", self._rep(), pids={100})
        self.assertTrue(any("supervisor pid 200 KHONG chay" in b for b in bad), bad)

    def test_tien_trinh_con_khong_con_chay(self):
        """Nhip tim con 'moi' nhung pid KHONG ton tai = bot da chet (so lieu CU)."""
        bad = WR.health("LIVE", self._rep(hb_age_s=5.0), pids={200})
        self.assertTrue(any("tien trinh con pid 100 KHONG chay" in b for b in bad), bad)

    def test_khong_biet_pid_thi_KHONG_bao_dong_gia(self):
        """(01/11) Lop loi B-037: `list_pids()` loi tra `set()` RONG ⇒ `health()` thay
        "sup/pid khong nam trong tap rong" ⇒ bao **"pid KHONG chay"** cho CA supervisor lan
        tien trinh con DU CA HAI dang chay. Do that: hang doi LIVE co 2 cau bao dong SAI
        ("supervisor pid 91852 KHONG chay" + "tien trinh con pid 44840 KHONG chay") sinh
        lech nhau 0,4 giay, trong khi `Get-CimInstance` cho thay ca 2 pid VAN SONG.
        `pids=None` = KHONG BIET ⇒ bo qua phan kiem pid (khong doan bua).
        """
        bad = WR.health("LIVE", self._rep(), pids=None)
        self.assertEqual([b for b in bad if "KHONG chay" in b], [], bad)

    def test_build_report_khi_khong_biet_pid_thi_khong_crash(self):
        """`build_report` cu goi `len(pids)` ⇒ `len(None)` = TypeError khi tasklist loi."""
        tmp = tempfile.TemporaryDirectory()
        (Path(tmp.name) / "logs").mkdir(parents=True, exist_ok=True)
        old = WR.list_pids
        WR.list_pids = lambda run=None: None            # gia lap tasklist loi
        try:
            rep = WR.build_report(dirs={"X": Path(tmp.name)})
        finally:
            WR.list_pids = old
            tmp.cleanup()
        self.assertFalse(rep["pids_known"], "tasklist loi ⇒ phai bao KHONG BIET")
        self.assertEqual(rep["pids"], 0)

    def test_nhip_tim_cu(self):
        bad = WR.health("LIVE", self._rep(hb_age_s=5000.0), pids={100, 200})
        self.assertTrue(any("nhip tim cu" in b for b in bad), bad)

    def test_khong_co_supervisor(self):
        bad = WR.health("LIVE", self._rep(supervisor_pid=0), pids=set())
        self.assertTrue(any("khong co supervisor" in b for b in bad), bad)

    def test_kill_switch_dang_ngung(self):
        bad = WR.health("LIVE", self._rep(kill_tripped=True, kill_reason="x"), pids={100, 200})
        self.assertTrue(any("KILL-SWITCH" in b for b in bad), bad)



class TestVerdict(unittest.TestCase):
    def test_ok_khi_khong_van_de_va_khong_tai_phat(self):
        inst = [{"name": "LIVE", "problems": [],
                 "sightings": {"B-023": {"n": 0, "pattern": "-2022"}}}]
        v = WR.verdict(inst)
        self.assertTrue(v["ok"])
        self.assertEqual(v["regressions"], [])

    def test_tai_phat_lam_sai_ket_luan(self):
        inst = [{"name": "LIVE", "problems": [],
                 "sightings": {"B-023": {"n": 3, "pattern": "-2022",
                                         "last_ts": _ts("2026-10-20 10:00:00")}}}]
        v = WR.verdict(inst)
        self.assertFalse(v["ok"])
        self.assertEqual(len(v["regressions"]), 1)
        self.assertIn("B-023", v["regressions"][0])


class TestState(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "regress_watch.json"

    def test_mark_fixed_ghi_moc(self):
        r = WR.mark_fixed("B-023", now=lambda: 1234.0, path=self.path)
        self.assertTrue(r["ok"])
        self.assertEqual(WR.load_state(self.path)["fixed_at"]["B-023"], 1234.0)

    def test_mark_fixed_giu_moc_cu_cua_lop_khac(self):
        WR.mark_fixed("B-022", now=lambda: 1.0, path=self.path)
        WR.mark_fixed("B-023", now=lambda: 2.0, path=self.path)
        self.assertEqual(WR.load_state(self.path)["fixed_at"], {"B-022": 1.0, "B-023": 2.0})

    def test_file_hong_thi_tra_rong(self):
        self.path.write_text("{khong-phai-json", encoding="utf-8")
        self.assertEqual(WR.load_state(self.path), {})

    def test_touch_state_ghi_vet_lan_kiem_tra(self):
        """Phai chung minh duoc watcher CON CHAY (last_check) — khong chi khi co vi pham."""
        rep = {"ts": 555.0, "ok": True, "problems": [], "regressions": []}
        st = WR.touch_state(rep, state={}, path=self.path)
        self.assertEqual(st["last_check"], 555.0)
        self.assertTrue(st["last_ok"])
        saved = WR.load_state(self.path)
        self.assertEqual(saved["last_check"], 555.0)
        self.assertEqual(saved["last_problems"], [])

    def test_touch_state_ghi_ca_van_de(self):
        rep = {"ts": 7.0, "ok": False, "problems": ["LIVE: nhip tim cu"], "regressions": ["B-023"]}
        st = WR.touch_state(rep, state={}, path=self.path)
        self.assertEqual(st["last_problems"], ["LIVE: nhip tim cu", "B-023"])
        self.assertFalse(st["last_ok"])


class TestNotify(unittest.TestCase):
    def _rep(self) -> dict:
        return {"instances": [{"name": "LIVE",
                               "sightings": {"B-023": {"n": 2, "pattern": "-2022",
                                                       "last_ts": time.time(),
                                                       "sample": ["close X failed: -2022"]}}}],
                "problems": [], "regressions": ["x"]}

    def test_bao_DUNG_1_lan(self):
        st_path = Path(tempfile.mkdtemp()) / "regress_watch.json"
        calls: list = []

        def fake_add(question, **kw):
            calls.append((question, kw))
            return {"ok": True, "id": len(calls)}

        r1 = WR.notify(self._rep(), state={}, enqueue=fake_add, path=st_path)
        self.assertEqual(len(r1["sent"]), 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["priority"], "high")
        r2 = WR.notify(self._rep(), state=r1["state"], enqueue=fake_add, path=st_path)
        self.assertEqual(r2["sent"], [], "da bao roi -> khong bao lai (khong spam)")

    def test_tai_phat_TANG_LEN_thi_bao_lai_sau_cooldown(self):
        """Khong duoc im lang vinh vien: so lan tang + qua cooldown ⇒ bao lai."""
        st_path = Path(tempfile.mkdtemp()) / "regress_watch.json"
        calls: list = []
        r1 = WR.notify(self._rep(), state={}, now=lambda: 1000.0, path=st_path,
                       enqueue=lambda q, **k: calls.append(q) or {"ok": True})
        self.assertEqual(len(r1["sent"]), 1)
        rep2 = self._rep()
        rep2["instances"][0]["sightings"]["B-023"]["n"] = 5
        r2 = WR.notify(rep2, state=r1["state"], now=lambda: 1000.0 + 60, path=st_path,
                       enqueue=lambda q, **k: calls.append(q) or {"ok": True})
        self.assertEqual(r2["sent"], [], "so lan tang nhung CHUA qua cooldown -> chua bao")
        r3 = WR.notify(rep2, state=r2["state"], now=lambda: 1000.0 + 7200, path=st_path,
                       enqueue=lambda q, **k: calls.append(q) or {"ok": True})
        self.assertEqual(len(r3["sent"]), 1, "qua cooldown + so lan tang -> phai bao lai")
        self.assertEqual(len(calls), 2)

    def test_khong_co_tai_phat_thi_khong_bao(self):
        st_path = Path(tempfile.mkdtemp()) / "regress_watch.json"
        rep = {"instances": [{"name": "LIVE",
                              "sightings": {"B-023": {"n": 0, "pattern": "-2022"}}}]}
        r = WR.notify(rep, state={}, enqueue=lambda *a, **k: {"ok": True}, path=st_path)
        self.assertEqual(r["sent"], [])


class TestScanInstance(unittest.TestCase):
    """Doc 1 instance GIA (thu muc tam) -> dung moc da va + dung pid."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "logs").mkdir(parents=True, exist_ok=True)
        old = '2026-10-20 09:00:00 WARNING close A failed: binance {"code":-2022}'
        new = '2026-10-20 10:30:00 WARNING close B failed: binance {"code":-2022}'
        (self.dir / "logs" / "turbo_err.log").write_text(old + "\n" + new + "\n",
                                                        encoding="utf-8")
        (self.dir / "logs" / "heartbeat.json").write_text(
            json.dumps({"ts": time.time(), "pid": 111, "round": 7, "phase": "end"}),
            encoding="utf-8")
        (self.dir / "logs" / ".supervisor.lock").write_text("222", encoding="utf-8")
        (self.dir / "logs" / "entries_pause.json").write_text(
            json.dumps({"paused": True, "until": time.time() + 3600, "reason": "test"}),
            encoding="utf-8")

    def test_dem_dung_va_bat_tien_trinh_chet(self):
        base = {"fixed_at": {"B-023": _ts("2026-10-20 10:00:00")}}
        rep = WR.scan_instance("LIVE", self.dir, baseline=base, pids={222})
        self.assertEqual(rep["sightings"]["B-023"]["n"], 1,
                         "chi tinh dong SAU moc da va")
        self.assertTrue(rep["supervisor_alive"])
        self.assertFalse(rep["child_alive"], "pid 111 khong co trong danh sach -> phai bat")
        self.assertTrue(any("KHONG chay" in p for p in rep["problems"]))
        self.assertGreater(rep["paused_until"], time.time())

    def test_khi_pid_con_song_thi_khong_bao(self):
        base = {"fixed_at": {"B-023": _ts("2026-10-20 10:00:00")}}
        rep = WR.scan_instance("LIVE", self.dir, baseline=base, pids={111, 222})
        self.assertEqual(rep["problems"], [], rep["problems"])
        self.assertTrue(rep["child_alive"])


class TestTaskCommand(unittest.TestCase):
    def test_lenh_task_co_check_va_nhay_kep(self):
        cmd = WR.task_command(python_exe="C:\\py\\python.exe",
                              script="C:\\x\\watch_regress.py", target="both")
        self.assertIn('"C:\\x\\watch_regress.py"', cmd)
        self.assertIn("--check", cmd)
        self.assertIn("--target both", cmd)
        self.assertTrue(cmd.startswith('"'))


class TestListPidsAnCuaSo(unittest.TestCase):
    """(21/10) `tasklist` phải chạy NGẦM — nếu không, mỗi 10 phút (Task Scheduler) một cửa
    sổ cmd đen nhảy lên giữa màn hình (người dùng đã báo)."""

    def test_truyen_co_an_cua_so(self):
        calls: list = []

        def fake_run(cmd, **kw):
            calls.append((cmd, kw))

            class R:
                stdout = '"python.exe","1234","Console","1","10 K"\n'
            return R()

        pids = WR.list_pids(run=fake_run)
        self.assertIn(1234, pids)
        cmd, kw = calls[0]
        self.assertEqual(cmd[0], "tasklist")
        if sys.platform == "win32":
            import subprocess
            self.assertEqual(kw.get("creationflags"), subprocess.CREATE_NO_WINDOW,
                             "thiếu cờ này ⇒ cửa sổ console nhảy lên")
            self.assertIn("startupinfo", kw)

    def test_tasklist_loi_thi_tra_None_chu_khong_phai_set_rong(self):
        """(01/11) Lop loi B-037: `set()` rong bi hieu la "0 pid dang chay" ⇒ bao dong gia.
        Loi ⇒ `None` = KHONG BIET."""
        def boom(cmd, **kw):
            raise OSError("tasklist khong chay duoc")

        self.assertIsNone(WR.list_pids(run=boom))


class TestTuGomLenhTrung(unittest.TestCase):
    """(01/11) Quyet dinh nguoi van hanh: "**lenh neu trung bo qua** lam cap giao dich khac"
    ⇒ watcher phai TU GOM lenh bao ve TRUNG, chi hoi khi tu gom THAT BAI.

    Truoc day moi gio 1 cau hoi "1 cap lenh bao ve TRUNG -> gom lai" du tinh trang do chi la
    ANH CHUP CU (do that 01/11: hang doi LIVE co 90 cau, 88 cau y nguyen; `orders_audit
    --target live --dedupe` xac nhan "giu 2, huy 0" ⇒ khong co gi de sua).
    """

    DUP = ("LIVE: 1 cap lenh bao ve TRUNG -> gom lai "
           "(python tools/orders_audit.py --dedupe)")

    def _rep(self, probs):
        return {"instances": [{"name": "LIVE", "dir": "x", "problems": list(probs),
                               "sightings": {}}],
                "problems": list(probs), "regressions": [], "ok": not probs}

    def _ok(self, argv, **kw):
        class R:
            returncode = 0
            stdout = "GIU / HUY (gom lai): giu 2, huy 0"
        return R()

    def _fail(self, argv, **kw):
        raise OSError("khong goi duoc san")

    def test_tu_gom_roi_BO_van_de_khoi_bao_cao(self):
        rep = self._rep([self.DUP])
        acts = WR.apply_auto_dedupe(rep, runner=self._ok)
        self.assertEqual(len(acts), 1)
        self.assertTrue(acts[0]["ok"])
        self.assertEqual(rep["instances"][0]["problems"], [], "da tu gom ⇒ khong hoi nua")
        self.assertEqual(rep["problems"], [])
        self.assertTrue(rep["ok"], "ket luan phai duoc tinh LAI sau khi tu sua")

    def test_tu_gom_that_bai_thi_VAN_BAO(self):
        rep = self._rep([self.DUP])
        acts = WR.apply_auto_dedupe(rep, runner=self._fail)
        self.assertFalse(acts[0]["ok"])
        self.assertEqual(rep["instances"][0]["problems"], [self.DUP],
                         "tu gom that bai ⇒ KHONG duoc im lang")
        self.assertFalse(rep["ok"])

    def test_van_de_khac_khong_bi_dung_toi(self):
        rep = self._rep(["LIVE: 1 vi the TRAN (khong SL/TP): X"])
        self.assertEqual(WR.apply_auto_dedupe(rep, runner=self._ok), [])
        self.assertEqual(rep["instances"][0]["problems"],
                         ["LIVE: 1 vi the TRAN (khong SL/TP): X"])

    def test_lenh_tu_gom_dung_cong_cu_va_dung_instance(self):
        seen: list = []

        def fake(argv, **kw):
            seen.append((argv, kw))

            class R:
                returncode = 0
                stdout = ""
            return R()

        WR.auto_dedupe(Path("C:/x/atb-live"), runner=fake)
        argv, kw = seen[0]
        self.assertTrue(str(argv[1]).endswith("orders_audit.py"))
        self.assertEqual(argv[argv.index("--target") + 1], "live")
        self.assertIn("--dedupe", argv)
        self.assertEqual(kw["cwd"], str(Path("C:/x/atb-live")))
        WR.auto_dedupe(Path("C:/x/autonomous-trading-bot"), runner=fake)
        self.assertEqual(seen[1][0][seen[1][0].index("--target") + 1], "testnet")


class TestHoiDongNen(unittest.TestCase):
    """(21/10) Watcher phải đọc nhịp tim HỘI ĐỒNG NỀN: 'bị chặn' ≠ 'im lặng'."""

    def _rep(self, **kw):
        base = {"pid": 1, "supervisor_pid": 2, "hb_age_s": 1.0}
        base.update(kw)
        return base

    def test_khong_lap_thi_khong_bao(self):
        self.assertEqual(WR.health("TESTNET", self._rep()), [])

    def test_nhip_tim_hoi_dong_tuoi_thi_khong_bao(self):
        rep = self._rep(council_installed=True, council_hb_age_s=120.0)
        self.assertEqual(WR.health("TESTNET", rep), [])

    def test_nhip_tim_hoi_dong_cu_thi_bao(self):
        rep = self._rep(council_installed=True, council_hb_age_s=5000.0)
        bad = WR.health("TESTNET", rep)
        self.assertTrue(any("hoi dong NEN im lang" in b for b in bad), bad)

    def test_bi_chan_nhung_con_nhip_thi_khong_bao(self):
        rep = self._rep(council_installed=True, council_hb_age_s=60.0,
                        council_blocked=True, council_mode="cycles_blocked")
        self.assertEqual(WR.health("TESTNET", rep), [])

    def test_con_nhip_nhung_khong_du_phieu_thi_bao(self):
        """(B-109) Nhip tim "ok" suot 17 ngay trong khi moi lan hoi deu 0 phieu."""
        base = Path(tempfile.mkdtemp()) / "bot"
        (base / "logs").mkdir(parents=True)
        cu, du = {"mode": "live", "rule": "quorum", "verdict": "VETO"}, {"mode": "live", "rule": "majority", "verdict": "VETO"}
        loi, thu = {"mode": "live", "verdict": "ERROR"}, {"mode": "dry-run", "verdict": "DRY_RUN"}

        def bao(rows, hb_age=60.0):
            now = time.time()
            (base / "logs" / "council_daemon.json").write_text(json.dumps({"last_results": rows}), encoding="utf-8")
            (base / "logs" / "council_heartbeat.json").write_text(json.dumps({"ts": now - hb_age}), encoding="utf-8")
            return [b for b in WR.scan_instance("X", base, pids=set())["problems"] if "hoi dong" in b]

        self.assertEqual(bao([cu, cu, du]), [], "da co lai phieu thi het bao")
        self.assertEqual(bao([du, cu, cu, thu]), [], "2 lan le chua phai la im lang")
        b3, b4 = bao([du, cu, loi, thu, cu]), bao([cu, cu, cu, cu])
        self.assertIn("3 lan hoi lien tiep khong du phieu", b3[0])
        self.assertEqual(WR.problem_id("X", b3[0]), "council")
        self.assertEqual(WR.HG.incident_signature("X", b3[0]), WR.HG.incident_signature("X", b4[0]))
        self.assertEqual(len(bao([cu] * 5, hb_age=9999.0)), 1, "nhip tim cu thi chi bao mot dong")
        self.assertEqual(WR.council_dry(base / "khong-co.json"), 0)

    def test_co_file_nhung_thieu_moc_thoi_gian(self):
        rep = self._rep(council_installed=True, council_hb_age_s=None)
        self.assertTrue(any("KHONG doc duoc moc thoi gian" in b
                            for b in WR.health("TESTNET", rep)))


class TestReadTailLines(unittest.TestCase):
    def test_cat_bot_dong_dau_khi_bi_gioi_han(self):
        p = Path(tempfile.mkdtemp()) / "log.txt"
        p.write_text("\n".join("dong %d" % i for i in range(50)) + "\n", encoding="utf-8")
        lines, cut = WR.read_tail_lines(p, max_bytes=60)
        self.assertTrue(cut)
        self.assertTrue(all(not ln.startswith("dong 0 ") for ln in lines))
        self.assertEqual(lines[-1], "dong 49")

    def test_file_thieu_thi_rong(self):
        lines, cut = WR.read_tail_lines(Path(tempfile.mkdtemp()) / "khong-co.txt")
        self.assertEqual(lines, [])
        self.assertFalse(cut)


class _FakeClient:
    """Client GIA: tra vi the/lenh cho dinh san (khong goi API that)."""

    def __init__(self, positions=None, orders=None, testnet=False):
        self._pos = positions or []
        self._ord = orders or []
        self.testnet = testnet

    def fetch_positions(self):
        return list(self._pos)

    def fetch_open_orders(self, symbol=None):
        return [o for o in self._ord
                if symbol is None or o.get("symbol") == symbol]


class TestBaoVeTrenSan(unittest.TestCase):
    """(22/10) Do PHU BAO VE dinh ky — lop loi B-028.

    Truoc day khong co gi kiem "moi vi the co du 1 SL + 1 TP": lenh bao ve TRUNG tich tu
    (B-013) den khi cham tran stop-order (`-4045`) moi biet, va vi the TRAN (khong SL/TP)
    thi khong ai thay. Do that 22/10: LIVE co vi the BICO voi **4** lenh bao ve.
    """

    def _cli(self):
        return _FakeClient(
            positions=[{"symbol": "SOL/USDT:USDT", "contracts": 2},
                       {"symbol": "ADA/USDT:USDT", "contracts": 1}],
            orders=[{"symbol": "SOL/USDT:USDT", "type": "STOP_MARKET"},
                    {"symbol": "SOL/USDT:USDT", "type": "STOP_MARKET"},
                    {"symbol": "SOL/USDT:USDT", "type": "TAKE_PROFIT_MARKET"}])

    def test_refresh_orders_tra_naked_va_dupes_va_ghi_snapshot(self):
        base = Path(tempfile.mkdtemp())
        s = WR.refresh_orders(base, client=self._cli(), write=True)
        self.assertEqual(s["naked"], ["ADA/USDT:USDT"])
        self.assertEqual(list(s["dupes"]), ["SOL/USDT:USDT"])
        snap = json.loads((base / "logs" / "orders_snapshot.json").read_text(encoding="utf-8"))
        self.assertEqual(snap["naked"], ["ADA/USDT:USDT"])

    def test_refresh_orders_loi_san_thi_tra_err_khong_crash(self):
        class Boom:
            testnet = False

            def fetch_positions(self):
                raise RuntimeError("san loi")

        s = WR.refresh_orders(Path(tempfile.mkdtemp()), client=Boom(), write=False)
        self.assertIn("err", s)

    def test_health_bat_vi_the_tran_va_lenh_bao_ve_trung(self):
        rep = {"name": "LIVE", "pid": 100, "supervisor_pid": 200, "hb_age_s": 5.0,
               "kill_tripped": False, "naked": ["ADA/USDT:USDT"], "dupes": 1}
        bad = WR.health("LIVE", rep, pids={100, 200})
        self.assertTrue(any("TRAN (khong SL/TP)" in b for b in bad), bad)
        self.assertTrue(any("bao ve TRUNG" in b for b in bad), bad)

    def test_khong_co_van_de_bao_ve_thi_khoe(self):
        rep = {"name": "LIVE", "pid": 100, "supervisor_pid": 200, "hb_age_s": 5.0,
               "kill_tripped": False, "naked": [], "dupes": 0}
        self.assertEqual(WR.health("LIVE", rep, pids={100, 200}), [])

    def test_problem_kind_on_dinh_khi_SO_thay_doi(self):
        """Khoa phai theo LOAI (nhip tim cu 620s vs 999s = cung 1 khoa) — neu khong se spam."""
        self.assertEqual(WR.problem_kind("LIVE: nhip tim cu 620s > 300s"), "heartbeat")
        self.assertEqual(WR.problem_kind("LIVE: nhip tim cu 999s > 300s"), "heartbeat")
        self.assertEqual(WR.problem_kind("LIVE: KILL-SWITCH dang ngung (lo)"), "kill")
        self.assertEqual(WR.problem_kind("LIVE: 1 cap lenh bao ve TRUNG -> gom lai"), "dupes")
        self.assertEqual(WR.problem_kind("LIVE: 1 vi the TRAN (khong SL/TP): X"), "naked")
        self.assertEqual(WR.problem_kind("chuyen gi do la"), "khac")

    def test_notify_day_van_de_tien_trinh_vao_hang_doi(self):
        """Van de tien trinh/an toan truoc day chi IN ra ⇒ nay phai vao `ops_queue`."""
        rep = {"instances": [{"name": "LIVE", "sightings": {},
                              "problems": ["LIVE: KILL-SWITCH dang ngung (thua 2 lenh)"]}],
               "problems": ["x"], "regressions": []}
        calls: list = []
        st_path = Path(tempfile.mkdtemp()) / "regress_watch.json"
        enq = lambda q, **k: calls.append((q, k)) or {"ok": True}   # noqa: E731
        r1 = WR.notify(rep, state={}, now=lambda: 1000.0, path=st_path, enqueue=enq)
        self.assertEqual(len(r1["sent"]), 1)
        self.assertEqual(calls[0][1]["priority"], "high")
        self.assertIn("KILL-SWITCH", calls[0][0])
        r2 = WR.notify(rep, state=r1["state"], now=lambda: 1060.0, path=st_path, enqueue=enq)
        self.assertEqual(r2["sent"], [], "con trong cooldown -> khong spam")
        r3 = WR.notify(rep, state=r2["state"], now=lambda: 1000.0 + 7200, path=st_path,
                       enqueue=enq)
        self.assertEqual(len(r3["sent"]), 1, "van con loi + qua cooldown -> bao lai")
        self.assertEqual(len(calls), 2)

    def test_notify_khong_bao_khi_khong_co_van_de(self):
        rep = {"instances": [{"name": "LIVE", "sightings": {}, "problems": []}],
               "problems": [], "regressions": []}
        r = WR.notify(rep, state={}, path=Path(tempfile.mkdtemp()) / "s.json",
                      enqueue=lambda *a, **k: {"ok": True})
        self.assertEqual(r["sent"], [])


    def test_notify_dinh_kem_DUONG_DAN_hang_doi_cua_instance(self):
        """(26/10) Cau hoi cua LIVE phai vao hang doi cua `atb-live` (khong phai TESTNET):
        task chay `--target both` tu repo TESTNET nen khong the doan theo cwd."""
        rep = {"instances": [{"name": "LIVE", "dir": "C:\\x\\atb-live", "sightings": {},
                              "problems": ["LIVE: 1 vi the TRAN (khong SL/TP): X"]}],
               "problems": ["x"], "regressions": []}
        got: dict = {}

        def fake(q, **kw):
            got.update(kw)
            return {"ok": True}

        WR.notify(rep, state={}, now=lambda: 1.0,
                  path=Path(tempfile.mkdtemp()) / "s.json", enqueue=fake)
        self.assertIn("atb-live", str(got.get("open_path")))
        self.assertIn("ops_questions.json", str(got.get("open_path")))

    def test_notify_ghi_vet_khi_KHONG_ghi_duoc_hang_doi(self):
        """Neu hang doi khong ghi duoc thi phai co VET trong log — khong im lang."""
        d = Path(tempfile.mkdtemp())
        rep = {"instances": [{"name": "LIVE", "dir": str(d), "sightings": {},
                              "problems": ["LIVE: 1 vi the TRAN (khong SL/TP): X"]}],
               "problems": ["x"], "regressions": []}
        WR.notify(rep, state={}, now=lambda: 1.0, path=d / "regress_watch.json",
                  enqueue=lambda q, **k: {"ok": False, "path": "C:/Windows/System32/logs/q.json"})
        log = (d / "logs" / "regress_watch.log").read_text(encoding="utf-8")
        self.assertIn("KHONG GHI DUOC HANG DOI", log)


class TestBotQuenViThe(unittest.TestCase):
    """(29/12, B-125) Dung lai su co TESTNET 29/12: 4 lenh cua bot con tren san, so sach rong."""

    CUA_BOT = ("ADA/USDT:USDT", "ALGO/USDT:USDT", "LAB/USDT:USDT", "VTHO/USDT:USDT")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "logs").mkdir()
        (self.dir / "logs" / "turbo_err.log").write_text("", encoding="utf-8")
        (self.dir / "logs" / "heartbeat.json").write_text(
            json.dumps({"ts": time.time(), "pid": 111, "round": 7, "phase": "end"}), encoding="utf-8")
        (self.dir / "logs" / ".supervisor.lock").write_text("222", encoding="utf-8")
        self.so_sach([])

    def so_sach(self, syms):
        (self.dir / "logs" / "managed_state.json").write_text(
            json.dumps({"saved_ts": time.time(), "trades": {s: {} for s in syms}}), encoding="utf-8")

    def san(self, trong_luc_doc=None):
        ma = {**{s: "glowadoptsl1" for s in self.CUA_BOT}, "INJ/USDT:USDT": "q13s_1"}
        cli = _FakeClient(positions=[{"symbol": s, "contracts": 10, "entryPrice": 5.0} for s in ma],
                          orders=[{"symbol": s, "type": t, "clientOrderId": m} for s, m in ma.items()
                                  for t in ("STOP_MARKET", "TAKE_PROFIT_MARKET")])
        doc = cli.fetch_positions
        cli.fetch_positions = lambda: (trong_luc_doc and trong_luc_doc(), doc())[1]
        return cli

    def soi(self, cli=None):
        rep = WR.scan_instance("TESTNET", self.dir, pids={111, 222}, orders=True, client=cli or self.san())
        return rep, [p for p in rep["problems"] if WR.problem_kind(p) == "forgotten"]

    def test_su_co_29_12_thi_bao_ngay_lan_soi_dau(self):
        rep, quen = self.soi()
        self.assertEqual(len(rep["problems"]), 1, rep["problems"])
        self.assertTrue(quen and all(s in quen[0] for s in self.CUA_BOT), quen)
        self.assertNotIn("INJ", quen[0], "vi the cua nguon khac")
        hoi: list = []
        WR.notify({"instances": [rep]}, state={}, now=lambda: 1000.0, path=self.dir / "regress_watch.json",
                  enqueue=lambda q, **k: hoi.append((q, k["priority"])) or {"ok": True})
        self.assertEqual(len(hoi), 1)
        self.assertIn("QUEN 4 vi the", hoi[0][0])
        self.assertEqual(hoi[0][1], "high")

    def test_bot_dang_quan_ly_binh_thuong_thi_khong_bao(self):
        self.so_sach(self.CUA_BOT)
        self.assertEqual(self.soi()[0]["problems"], [])

    def test_so_sach_doi_dung_luc_dang_doc_san_thi_khong_bao_nham(self):
        self.assertEqual(self.soi(self.san(lambda: self.so_sach(self.CUA_BOT)))[1], [], "vua mo lenh")
        self.so_sach(self.CUA_BOT)
        self.assertEqual(self.soi(self.san(lambda: self.so_sach([])))[1], [], "vua dong lenh")

    def test_chi_dong_canh_bao_khi_da_doc_lai_duoc_san(self):
        rep, quen = self.soi()
        hoi = WR.PROBLEM_HEAD % "TESTNET" + quen[0]
        self.assertFalse(WR.problem_gone(rep, hoi), "van con bi quen")
        loi = self.san()
        loi.fetch_positions = mock.Mock(side_effect=RuntimeError("mat mang"))
        rep, quen = self.soi(loi)
        self.assertEqual(quen, [], "khong doc duoc san thi khong bao theo so lieu cu")
        self.assertFalse(WR.problem_gone(rep, hoi), "nhung cung chua duoc dong canh bao")
        self.so_sach(self.CUA_BOT)
        self.assertTrue(WR.problem_gone(self.soi()[0], hoi), "da tra lai so sach")

    def in_ra(self, ham, *a):
        with contextlib.redirect_stdout(io.StringIO()) as ra:
            ham(*a)
        return ra.getvalue()

    def test_chay_tay_cong_cu_nao_cung_thay(self):
        import orders_audit as OA
        rep = self.soi()[0]                                          # ghi `logs/orders_snapshot.json`
        self.assertIn("4 bi QUEN", self.in_ra(WR._print, {"instances": [rep], "ok": False, "problems": rep["problems"]}))
        self.assertIn("4 vi the bi QUEN", self.in_ra(WR.OPS._print, WR.OPS._instance("TESTNET", self.dir, 7.0), 7.0))
        (self.dir / ".env").write_text("BINANCE_API_KEY=x\nBINANCE_API_SECRET=x\nBINANCE_TESTNET=true\n", encoding="utf-8")
        with mock.patch.object(OA, "ROOT", self.dir), mock.patch.object(OA, "build_client", lambda *_a: self.san()):
            self.assertEqual(self.in_ra(OA.main, ["--target", "testnet"]).count("<-- BI QUEN"), 4)
            self.so_sach(self.CUA_BOT)
            self.assertNotIn("QUEN", self.in_ra(OA.main, ["--target", "testnet"]))

    def test_harness_audit_cung_thay(self):
        import harness_audit as HA
        import orders_audit as OA
        cli = self.san()
        lenh = cli.fetch_open_orders()
        checks: list = []
        with mock.patch.object(OA, "build_client", lambda *_a: cli), mock.patch.object(OA, "algo_orders", lambda _c: lenh):
            HA._chk_protection(checks, {}, "TESTNET", base=self.dir)
            self.so_sach(self.CUA_BOT)
            HA._chk_protection(checks, {}, "TESTNET", base=self.dir)
        self.assertEqual([c["level"] for c in checks], ["FAIL", "OK"])
        self.assertIn("QUEN", str(checks[0]))


class TestCanhBaoAgentHetQuota(unittest.TestCase):
    """(06/11, B-041) Cau dao agent / het quota thang truoc day KHONG ai duoc bao.

    Do that 05-14/10: Copilot het quota thang -> 5 loi lien tiep -> `disabled_by`
    bat provider `copilot` -> hoi dong mat 1 giong suot 9 ngay, nguoi van hanh chi
    thay "hoi dong im lang" ma khong biet vi sao.
    """

    def test_provider_bi_cau_dao_tat_thi_bao(self):
        rep = {"pid": 1, "supervisor_pid": 2, "hb_age_s": 1.0,
               "agent_state": {"disabled_by": {"copilot": "loi lien tiep 5 lan"}}}
        bad = WR.health("TESTNET", rep, pids={1, 2})
        self.assertTrue(any("copilot" in b and "reset-budget" in b for b in bad), bad)

    def test_tat_toan_cuc_thi_bao(self):
        rep = {"pid": 1, "supervisor_pid": 2, "hb_age_s": 1.0,
               "agent_state": {"disabled": "loi lien tiep 5 lan"}}
        bad = WR.health("LIVE", rep, pids={1, 2})
        self.assertTrue(any("TAT TOAN CUC" in b for b in bad), bad)

    def test_quota_trong_24h_thi_bao(self):
        rep = {"pid": 1, "supervisor_pid": 2, "hb_age_s": 1.0,
               "quota_hits": {"n": 3}}
        bad = WR.health("TESTNET", rep, pids={1, 2})
        self.assertTrue(any("monthly quota" in b for b in bad), bad)

    def test_he_khoe_thi_khong_bao(self):
        rep = {"pid": 1, "supervisor_pid": 2, "hb_age_s": 1.0,
               "agent_state": {"disabled": "", "disabled_by": {}},
               "quota_hits": {"n": 0}}
        self.assertEqual(WR.health("TESTNET", rep, pids={1, 2}), [])

    def test_notify_tu_don_canh_bao_cu_khi_orders_checked_va_sach(self):
        """(B-108) Dong theo CHINH hang doi, ke ca khi so `notified` da mat; chua biet thi giu lai."""
        base = Path(tempfile.mkdtemp()) / "bot"
        (base / "logs").mkdir(parents=True)
        q = base / "logs" / "ops_questions.json"
        van_de = {"tran": "2 vi the TRAN (khong SL/TP): X, Y", "pid": "supervisor pid 12 KHONG chay",
                  "council": "hoi dong NEN im lang 999s > 300s", "tim": "nhip tim cu 640s > 300s",
                  "ai": "provider AI 'a' bi cau dao TAT (loi)", "kill": "KILL-SWITCH dang ngung (lo)"}
        ids = {k: OQ.add(WR.PROBLEM_HEAD % "TESTNET" + "TESTNET: " + t, open_path=q)["id"]
               for k, t in van_de.items()}
        ids["nguoi"] = OQ.add("Co nen doi san?", open_path=q)["id"]
        ids["live"] = OQ.add(WR.PROBLEM_HEAD % "LIVE" + "LIVE: nhip tim cu 9s > 3s", open_path=q)["id"]

        def con_lai(orders_checked, pids_known):
            inst = {"name": "TESTNET", "dir": str(base), "sightings": {}, "orders_checked": orders_checked,
                    "problems": ["TESTNET: KILL-SWITCH dang ngung (lo)", "TESTNET: provider AI 'b' HOLD (x)"]}
            WR.notify({"instances": [inst], "pids_known": pids_known}, state={},
                      path=base / "regress_watch.json", auto_resolve_fn=OQ.auto_resolve)
            con = {x["id"] for x in OQ.open_items(open_path=q)}
            return {k for k, i in ids.items() if i in con}

        self.assertEqual(con_lai(False, False), {"kill", "tran", "pid", "nguoi", "live"})
        self.assertEqual(con_lai(True, True), {"kill", "nguoi", "live"})
        self.assertEqual(len(OQ.done_items(done_path=base / "logs" / "ops_queue.json")), 5)

    def test_lan_quet_sach_va_so_rong_van_don_hang_doi(self):
        """(B-108) Truoc day chi don khi dang co van de hoac so `notified` con dong."""
        rep = {"instances": [], "problems": [], "regressions": [], "ok": True}
        with mock.patch.multiple(WR, build_report=mock.DEFAULT, load_state=mock.DEFAULT, touch_state=mock.DEFAULT,
                                 notify=mock.DEFAULT) as m:
            m["build_report"].return_value, m["load_state"].return_value, m["touch_state"].return_value = rep, {}, {}
            self.assertEqual(WR.main(["--target", "testnet", "--quiet"]), 0)
        m["notify"].assert_called_once()

    def test_hai_van_de_loai_khac_khong_che_nhau(self):
        """(B-108) "Provider bi tat" va "het quota" cung loai "khac": truoc day cau thu hai bi nuot."""
        problems = ["LIVE: provider AI 'a' bi cau dao TAT (x)", "LIVE: 3 dong 'exceeded your monthly quota'"]
        rep = {"instances": [{"name": "LIVE", "sightings": {}, "problems": problems}]}
        kw = {"path": Path(tempfile.mkdtemp()) / "s.json", "enqueue": lambda q, **k: {"ok": True}}
        r = WR.notify(rep, state={}, now=lambda: 1000.0, **kw)
        self.assertEqual(len(r["sent"]), 2)
        problems[1] = "LIVE: 8 dong 'exceeded your monthly quota'"
        self.assertEqual(WR.notify(rep, state=r["state"], now=lambda: 1060.0, **kw)["sent"], [],
                         "chi doi so dong thi van dang trong cooldown")



if __name__ == "__main__":
    unittest.main()
