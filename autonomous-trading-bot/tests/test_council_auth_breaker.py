"""Lỗi xác thực của hội đồng phải NHÌN THẤY được, và cầu dao phải đếm đúng (09/12).

Bối cảnh thật (đo 07/12/2026, xem `CONTEXT.md`): seat `qwencloud/qwen3.8-27b` trả
**HTTP 401 Unauthorized** sau ~0.7s từ endpoint Singapore. Ba lớp lỗi khiến nó vô hình:

- **B-082**: `raise_for_status()` chỉ sinh `401 Client Error: Unauthorized for url: <URL dài>`,
  thân phản hồi (thứ duy nhất nói "key sai" hay "sai host") bị vứt; `note` của phiếu bị cắt
  **120 ký tự** nên URL ăn hết chỗ. `classify_provider_error` trả **ERR**, `reason_codes`
  không có mã AUTH nào ⇒ journal không phân loại được, người vận hành không biết sửa gì.
- **B-083**: `multi_model_council` tạo **2 instance** `AgentBudget` cùng trỏ 1 file
  (`budget` vòng 1 + `hard_budget` vòng ngân sách) và chạy nhiều luồng. `save()` ghi NGUYÊN
  dict nên instance giữ snapshot cũ **xóa `disabled_by` / lùi `errors_by`** của instance kia
  ⇒ cầu dao không bao giờ đếm đủ ngưỡng, provider chết không bao giờ bị tắt.
- **B-084**: `_mark_provider_exhausted` có guard `len(models) < 2` ⇒ provider **1 seat**
  không bao giờ bị pause/log, nằm mãi trong roster (hội đồng khai 5 model nhưng chỉ 4 phiếu).

Tất cả test ở đây OFFLINE: không gọi mạng, không đụng `logs/` thật (dùng thư mục tạm).
"""
from __future__ import annotations

import concurrent.futures as _fut
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests                      # noqa: E402
import agents as A                   # noqa: E402
import reason_codes as RC            # noqa: E402

URL = "https://ap-southeast-1.maas.qwencloudapi.com/compatible-mode/v1/chat/completions"
BODY = '{"error":{"message":"Invalid API-key provided.","request_id":"req-abc123"}}'
LEGACY = "401 Client Error: Unauthorized for url: " + URL


class _Resp:
    """Response giả lập: có `status_code`/`text`/`raise_for_status` như requests thật."""

    def __init__(self, code: int, body: str = "", url: str = URL):
        self.status_code = code
        self.text = body
        self.url = url

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(
                "%d Client Error: Unauthorized for url: %s" % (self.status_code, self.url),
                response=self)

    def json(self):
        return {"choices": [{"message": {"content": '{"action":"ALLOW","confidence":0.5}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


def _note_cua_phieu(exc: BaseException) -> str:
    """Đúng cách `AgentLayer.vote` ghi note: 'loi provider: ' + str(e)[:120]."""
    return ("loi provider: " + str(exc))[:120]


class TestLoi401KhongBiVut(unittest.TestCase):
    """B-082: mã HTTP + thân phản hồi phải sống sót qua ngưỡng cắt 120 ký tự."""

    def test_401_giu_ma_va_than_phan_hoi(self):
        with self.assertRaises(requests.exceptions.HTTPError) as cm:
            A._raise_http(_Resp(401, BODY))
        msg = str(cm.exception)
        self.assertTrue(msg.startswith("HTTP 401:"), msg)
        self.assertIn("Invalid API-key provided.", msg)
        self.assertEqual(cm.exception.response.status_code, 401,
                         "phải giữ `response` để _is_transient_error còn đúng")

    def test_ly_do_song_sot_qua_nguong_cat_120(self):
        with self.assertRaises(requests.exceptions.HTTPError) as cm:
            A._raise_http(_Resp(401, BODY))
        note = _note_cua_phieu(cm.exception)
        self.assertLessEqual(len(note), 120)
        self.assertIn("401", note)
        self.assertIn("Invalid API-key", note,
                      "note 120 ký tự phải chở LÝ DO, không chở URL dài")
        self.assertNotIn("maas.qwencloudapi.com", note)

    def test_401_khong_retry_429_va_5xx_van_retry(self):
        for code, transient in ((401, False), (403, False), (429, True), (503, True)):
            with self.assertRaises(requests.exceptions.HTTPError) as cm:
                A._raise_http(_Resp(code, BODY))
            self.assertEqual(A._is_transient_error(cm.exception), transient, str(code))

    def test_phan_loai_AUTH_ca_dang_cu_lan_dang_moi(self):
        for t in (LEGACY, "HTTP 401: " + BODY, "HTTP 403: forbidden",
                  "Invalid API-key provided.", "invalid api key"):
            self.assertEqual(A.classify_provider_error(1, t), "AUTH", t)

    def test_khong_lam_loan_cac_ma_cu(self):
        self.assertEqual(A.classify_provider_error(0, "OK"), "OK")
        self.assertEqual(A.classify_provider_error(1, 'Error: Model "x" is not available.'),
                         "MODEL_GATED")
        self.assertEqual(A.classify_provider_error(1, "402 Payment Required"), "PAYMENT")
        self.assertEqual(A.classify_provider_error(1, "insufficient quota"), "QUOTA")
        self.assertEqual(A.classify_provider_error(1, "rate limit 429"), "RATE")
        self.assertEqual(A.classify_provider_error(1, "read ECONNRESET"), "NETWORK")
        self.assertEqual(A.classify_provider_error(1, "bi loi la"), "ERR")

    def test_journal_co_ma_PROVIDER_AUTH(self):
        with self.assertRaises(requests.exceptions.HTTPError) as cm:
            A._raise_http(_Resp(401, BODY))
        note = _note_cua_phieu(cm.exception)
        self.assertEqual(RC.normalize("", note), "PROVIDER_AUTH")
        self.assertEqual(RC.kind_of("PROVIDER_AUTH"), "tool")
        self.assertEqual(RC.classify_text("Invalid API-key provided."), "PROVIDER_AUTH",
                         "'invalid api-key' là lỗi XÁC THỰC, không phải DATA_INVALID")

    def test_loi_khong_phai_HTTPError_thi_giu_nguyen(self):
        class _Fake:
            status_code = 401
            text = BODY

            def raise_for_status(self):
                raise RuntimeError("đối tượng giả lập (test/Proxy)")

        with self.assertRaises(RuntimeError):
            A._raise_http(_Fake())

    def test_than_rong_thi_giu_message_cu(self):
        with self.assertRaises(requests.exceptions.HTTPError) as cm:
            A._raise_http(_Resp(401, ""))
        self.assertIn("401 Client Error", str(cm.exception))

    def test_provider_that_bai_401_mang_theo_ly_do(self):
        """Đi qua CHÍNH call site của OpenAICompatProvider.complete (không chỉ helper)."""
        p = A.OpenAICompatProvider(model="qwen3.8-27b", api_key="k",
                                   base_url="https://example.invalid/v1", json_mode=True)
        with mock.patch.object(requests, "post", return_value=_Resp(401, BODY)):
            with self.assertRaises(requests.exceptions.HTTPError) as cm:
                p.complete("s", "u", timeout=1.0)
        self.assertIn("Invalid API-key provided.", str(cm.exception))
        self.assertEqual(A.classify_provider_error(1, str(cm.exception)), "AUTH")

    def test_400_van_ha_cap_json_mode_nhu_cu(self):
        """Regress: 400/404/422 vẫn được hạ cấp schema -> object -> off."""
        p = A.OpenAICompatProvider(model="m", api_key="k",
                                   base_url="https://example.invalid/v1", json_mode=True)
        with mock.patch.object(requests, "post",
                               side_effect=[_Resp(400, "bad response_format"), _Resp(200)]):
            out = p.complete("s", "u", timeout=1.0)
        self.assertEqual(p.json_mode_used, "object")
        self.assertIn("ALLOW", out["text"])


class TestCauDaoKhongGhiDeNhau(unittest.TestCase):
    """B-083: 2 instance / nhiều luồng cùng 1 file không được xóa dấu nhau."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "state.json")

    def _b(self, **kw):
        kw.setdefault("max_errors", 2)
        return A.AgentBudget(self.path, **kw)

    def test_instance_cu_khong_xoa_disabled_by(self):
        b1, b2 = self._b(), self._b()          # cả 2 nạp snapshot TRƯỚC khi có lỗi
        b1.note(ok=False, reason="401", provider="qwencloud")
        b1.note(ok=False, reason="401", provider="qwencloud")
        self.assertTrue(b1.provider_disabled("qwencloud"))
        b2.note(ok=True, provider="copilot")   # phiếu THÀNH CÔNG của provider khác
        self.assertTrue(self._b().provider_disabled("qwencloud"),
                        "save() của instance cũ không được xóa cầu dao của instance kia")
        self.assertTrue(b2.provider_disabled("qwencloud"))

    def test_errors_by_khong_bi_lui(self):
        b1, b2 = self._b(max_errors=99), self._b(max_errors=99)
        b1.note(ok=False, reason="401", provider="qwencloud")
        b2.note(ok=False, reason="401", provider="qwencloud")
        st = json.loads(Path(self.path).read_text(encoding="utf-8"))
        self.assertEqual(st["errors_by"]["qwencloud"], 2,
                         "2 lỗi phải đếm là 2, không phải 1 (ghi đè snapshot)")

    def test_song_song_khong_mat_increment(self):
        b1, b2 = self._b(max_errors=1000), self._b(max_errors=1000)

        def work(b):
            for _ in range(5):
                b.note(ok=False, reason="401", provider="qwencloud")

        with _fut.ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(work, [b1, b2] * 4))
        st = json.loads(Path(self.path).read_text(encoding="utf-8"))
        self.assertEqual(st["errors_by"]["qwencloud"], 40)
        self.assertEqual(st["calls"], 40)

    def test_can_spend_thay_cau_dao_cua_instance_khac(self):
        b1, b2 = self._b(max_errors=1), self._b(max_errors=1)
        b1.note(ok=False, reason="401", provider="qwencloud")
        ok, why = b2.can_spend(provider="qwencloud")
        self.assertFalse(ok, "instance kia đã tắt provider thì KHÔNG được gọi tiếp")
        self.assertIn("TAT", why)
        self.assertTrue(b2.can_spend(provider="copilot")[0],
                        "chỉ tắt provider lỗi, không kéo cả hội đồng xuống")

    def test_sang_ngay_van_reset(self):
        now = [1_700_000_000.0]
        b = A.AgentBudget(self.path, daily_calls=5, now_fn=lambda: now[0])
        b.note(cost=0.25, ok=True)
        self.assertEqual(b.calls(), 1)
        now[0] += 86400.0
        b3 = A.AgentBudget(self.path, daily_calls=5, now_fn=lambda: now[0])
        self.assertEqual(b3.calls(), 0)
        self.assertEqual(b3.disabled(), "")

    def test_enable_xoa_ca_cau_dao_theo_provider(self):
        b = self._b(max_errors=1)
        b.note(ok=False, reason="401", provider="qwencloud")
        self.assertTrue(b.provider_disabled("qwencloud"))
        b.enable()
        self.assertEqual(b.provider_disabled("qwencloud"), "")
        self.assertEqual(self._b().provider_disabled("qwencloud"), "")

    def test_path_la_Path_van_ghi_duoc_file(self):
        """`save()` nối `self.path + '.tmp'`: Path + str = TypeError, bị nuốt im lặng.

        Trước khi đọc lại file thì state nằm trong bộ nhớ nên lỗi này KHÔNG lộ; đã có
        test thật truyền `path=Path(tmp)/'agent_state.json'` (test_agent_authority).
        """
        b = A.AgentBudget(Path(self.tmp) / "state.json", max_errors=2)
        b.note(ok=False, reason="401", provider="qwencloud")
        b.note(ok=False, reason="401", provider="qwencloud")
        self.assertTrue(b.provider_disabled("qwencloud"))
        self.assertTrue(Path(self.path).exists(), "state phải thật sự xuống file")

    def test_file_hong_khong_xoa_dem_loi(self):
        """FAIL-SAFE: `save()` nuốt mọi lỗi ghi file ⇒ mất file không được = 'chưa lỗi nào'."""
        b = self._b(max_errors=3)
        b.note(ok=False, reason="401", provider="qwencloud")
        b.note(ok=False, reason="401", provider="qwencloud")
        Path(self.path).write_text("{ hong", encoding="utf-8")
        b.note(ok=False, reason="401", provider="qwencloud")
        self.assertTrue(b.provider_disabled("qwencloud"),
                        "cầu dao là thiết bị an toàn: không đọc được file thì giữ đếm trong bộ nhớ")

    def test_save_that_bai_khong_mat_dem_loi(self):
        """Phản biện Challenger 09/12: file CŨ vẫn hợp lệ + `save()` hỏng ⇒ ghi đè mất đếm RAM.

        Đo thật trước khi vá: 3 lỗi + 1 lần ghi hỏng → `errors_by` kẹt ở 2, provider
        KHÔNG bị tắt dù ngưỡng = 3 (fail-open trên thiết bị an toàn).
        """
        b = self._b(max_errors=3)
        b.note(ok=False, reason="401", provider="qwencloud")
        real = A.os.replace

        def _boom(*a, **k):
            raise OSError("file bi lock (Windows)")

        A.os.replace = _boom
        try:
            b.note(ok=False, reason="401", provider="qwencloud")   # RAM=2, ghi hỏng
        finally:
            A.os.replace = real
        self.assertTrue(b._dirty, "save() thất bại phải đánh dấu state chưa xuống đĩa")
        b.note(ok=False, reason="401", provider="qwencloud")
        self.assertEqual(b.state["errors_by"]["qwencloud"], 3,
                         "lỗi thứ 3 phải nối tiếp đếm trong RAM, không lùi về 2")
        self.assertTrue(b.provider_disabled("qwencloud"))

    def test_merge_giu_dau_tat_cua_instance_khac(self):
        """Ghi file hỏng không được xóa dấu tắt của instance khác (union, fail-closed)."""
        b1, b2 = self._b(max_errors=1), self._b(max_errors=1)
        b1.note(ok=False, reason="401", provider="qwencloud")      # xuống đĩa
        real = A.os.replace

        def _boom(*a, **k):
            raise OSError("file bi lock (Windows)")

        A.os.replace = _boom
        try:
            b2.note(ok=False, reason="401", provider="copilot")    # chỉ trong RAM
        finally:
            A.os.replace = real
        b2.note(ok=True, provider="muse")                          # _sync phải hợp nhất
        self.assertTrue(b2.provider_disabled("qwencloud"), "dấu tắt trên đĩa phải còn")
        self.assertTrue(b2.provider_disabled("copilot"), "dấu tắt trong RAM phải còn")

    def test_khong_xoa_cau_dao_ngay_moi_cua_instance_khac(self):
        """Challenger thư 41, chiều 1: RAM ngày cũ + disk ngày mới (2 instance).

        Trước vá: `_merge` chọn ngày cũ → `_roll()` reset về 0 → xóa sạch counters/dấu
        tắt ngày mới của instance kia rồi ghi đè xuống disk (fail-open nguy hiểm).
        """
        now = [1_700_000_000.0]
        b1 = A.AgentBudget(self.path, max_errors=1, now_fn=lambda: now[0])
        b1.note(ok=False, reason="401", provider="qwencloud")      # ngày 1 xuống disk
        real = A.os.replace

        def _boom(*a, **k):
            raise OSError("file bi lock (Windows)")

        A.os.replace = _boom
        try:
            b1.note(ok=True, provider="muse")                      # RAM ngày 1, ghi hỏng
        finally:
            A.os.replace = real
        self.assertTrue(b1._dirty)
        now[0] += 86400.0
        b2 = A.AgentBudget(self.path, max_errors=1, now_fn=lambda: now[0])
        b2.note(ok=False, reason="401", provider="copilot")        # ngày 2: dấu tắt mới
        self.assertTrue(b2.provider_disabled("copilot"))
        b1.can_spend(provider="copilot")                           # _sync: r_day < d_day
        self.assertEqual(b1.state.get("day"), b2.state.get("day"),
                         "disk ngày mới hơn phải thắng, không reset về ngày cũ")
        self.assertTrue(b1.provider_disabled("copilot"),
                        "không được xóa dấu tắt ngày mới của instance kia")
        st = json.loads(Path(self.path).read_text(encoding="utf-8"))
        self.assertTrue((st.get("disabled_by") or {}).get("copilot"),
                        "dấu tắt ngày mới phải còn trên disk")

    def test_khong_lay_quota_ngay_cu_sang_ngay_moi(self):
        """Challenger thư 41, chiều 2: RAM ngày mới + disk ngày cũ (1 instance, save hỏng).

        Trước vá: `_roll()` reset RAM sang ngày mới nhưng save() lỗi → disk giữ ngày cũ;
        `_merge` max()/union() thẳng counters ngày cũ vào ngày mới → quota/lỗi/dấu tắt
        hôm qua khóa oan hôm nay (fail-closed sai ngày).
        """
        now = [1_700_000_000.0]
        b = A.AgentBudget(self.path, daily_calls=5, max_errors=1,
                          now_fn=lambda: now[0])
        b.note(ok=False, reason="401", provider="copilot")         # ngày 1: dấu tắt
        b.note(ok=True)
        self.assertTrue(b.provider_disabled("copilot"))
        now[0] += 86400.0
        real = A.os.replace

        def _boom(*a, **k):
            raise OSError("file bi lock (Windows)")

        A.os.replace = _boom
        try:
            b.can_spend()          # _roll reset RAM sang ngày 2, save() hỏng -> _dirty
        finally:
            A.os.replace = real
        self.assertTrue(b._dirty)
        self.assertEqual(b.state.get("day"), b.day())
        ok, _why = b.can_spend(provider="copilot")                 # _sync: r_day > d_day
        self.assertTrue(ok, "dấu tắt NGÀY CŨ không được khóa oan provider ngày mới")
        self.assertEqual(b.calls(), 0, "quota ngày cũ không được lây sang ngày mới")
        b.note(ok=True)                              # save thành công -> ghi đè ngày mới
        st = json.loads(Path(self.path).read_text(encoding="utf-8"))
        self.assertEqual(st.get("day"), b.state.get("day"))
        self.assertFalse((st.get("disabled_by") or {}).get("copilot"),
                         "dấu tắt ngày cũ không được ghi cứng vào file ngày mới")


class TestProviderMotSeatKhongBiBoRoi(unittest.TestCase):
    """B-084: provider 1 seat chết vì LỖI GỌI phải bị pause + báo, không nằm im trong roster."""

    def setUp(self):
        self._old = (dict(A._PROVIDER_BLOCKED), dict(A._PROVIDER_PAUSED_BEFORE))
        A._PROVIDER_BLOCKED.clear()
        A._PROVIDER_PAUSED_BEFORE.clear()
        self.cfg = SimpleNamespace(agent_provider_pause_sec=1800.0,
                                   agent_provider_billing_pause_sec=43200.0)

    def tearDown(self):
        A._PROVIDER_BLOCKED.clear()
        A._PROVIDER_BLOCKED.update(self._old[0])
        A._PROVIDER_PAUSED_BEFORE.clear()
        A._PROVIDER_PAUSED_BEFORE.update(self._old[1])

    def _dec(self, note: str) -> dict:
        return {"qwencloud/qwen3.8-27b": A.Decision(
            role="critic", agent="critic_agent", action="NO_OPINION", note=note)}

    def test_mot_seat_loi_401_bi_chan(self):
        A._mark_provider_exhausted(self._dec("loi provider: HTTP 401: " + BODY),
                                   log=None, cfg=self.cfg)
        self.assertTrue(A._PROVIDER_BLOCKED.get("qwencloud"),
                        "seat 1 model chết vì 401 phải bị pause, không bỏ rơi")
        self.assertTrue(A._provider_blocked("qwencloud", self.cfg))

    def test_mot_seat_abstain_that_thi_khong_bi_chan(self):
        for note in ("", "khong co y kien", "AGENT_ABSTAIN"):
            A._PROVIDER_BLOCKED.clear()
            A._mark_provider_exhausted(self._dec(note), log=None, cfg=self.cfg)
            self.assertFalse(A._PROVIDER_BLOCKED.get("qwencloud"),
                             "1 model không có ý kiến thật KHÔNG được coi là provider chết")

    def test_loi_luong_cung_bi_chan(self):
        A._mark_provider_exhausted(self._dec("loi luong: timeout"), log=None, cfg=self.cfg)
        self.assertTrue(A._PROVIDER_BLOCKED.get("qwencloud"))

    def test_nhieu_seat_van_nhu_cu(self):
        decs = {"qwencloud/a": A.Decision(role="critic", agent="x", note=""),
                "qwencloud/b": A.Decision(role="critic", agent="y", note="")}
        A._mark_provider_exhausted(decs, log=None, cfg=self.cfg)
        self.assertTrue(A._PROVIDER_BLOCKED.get("qwencloud"))

    def test_mot_seat_co_phieu_hop_le_thi_khong_chan(self):
        decs = {"qwencloud/qwen3.8-27b": A.Decision(
            role="critic", agent="x", action="ALLOW", note="")}
        A._mark_provider_exhausted(decs, log=None, cfg=self.cfg)
        self.assertFalse(A._PROVIDER_BLOCKED.get("qwencloud"))


if __name__ == "__main__":
    unittest.main()
