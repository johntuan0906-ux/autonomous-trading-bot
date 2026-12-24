"""B-107: bo test KHONG duoc ghi vao thu muc that cua bot.

Do that 24/12: 8 file test ghi thang vao `logs/` va `COUNCIL_GAPS.md`. `AGENTS.md` bao chay bo test
truoc khi bao xong, nen moi lan chay la xoa so "da gui" cua cau noi Telegram va so "da bao" cua bo canh
loi (canh bao cu bi gui lai, cau hoi cu khong bao gio tu dong) va chen phieu hoi dong gia vao nhat ky.

Bay (audit hook cua Python) dat luc import, tuc truoc test dau tien; ten file co `zz` de `discover`
chay test nay CUOI CUNG. Chay rieng tung file test thi bay chi thay nhung gi cung tien trinh.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.normcase(Path(__file__).resolve().parent.parent) + os.sep
WRITES: dict = {}                    # duong dan (tinh tu thu muc bot) -> test da ghi


def _target(event: str, args: tuple):
    """Duong dan bi GHI boi su kien nay; None neu chi doc."""
    if event == "open":
        path, mode, flags = args
        writing = (set(mode) & set("wax+") if isinstance(mode, str)
                   else (flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        return path if writing else None
    if event == "os.rename":         # ca os.replace
        return args[1]
    return args[0] if event in ("os.remove", "os.truncate") else None


def _running_test() -> str:
    frame = sys._getframe(2)
    while frame is not None:
        obj = frame.f_locals.get("self")
        if isinstance(obj, unittest.TestCase):
            return obj.id()
        frame = frame.f_back
    return "(luong nen hoac luc import)"


def _hook(event: str, args: tuple) -> None:
    if event not in ("open", "os.rename", "os.remove", "os.truncate"):
        return
    try:
        path = _target(event, args)
        if not isinstance(path, (str, bytes, os.PathLike)):
            return
        full = os.path.normcase(os.path.abspath(os.fsdecode(path)))
        if full.startswith(ROOT) and "__pycache__" not in full:
            WRITES.setdefault(full[len(ROOT):], _running_test())
    except Exception:  # noqa: BLE001 — bay hong khong duoc lam hong test khac
        pass


sys.addaudithook(_hook)


class TestKhongGhiThat(unittest.TestCase):
    def test_bay_bat_duoc_moi_kieu_ghi_va_bo_qua_viec_doc(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.normcase(os.path.abspath(tmp)) + os.sep
            with mock.patch.multiple(sys.modules[__name__], ROOT=base, WRITES={}):
                p = Path(tmp)
                (p / "a.json").write_text("1", encoding="utf-8")
                with open(p / "b.log", "a", encoding="utf-8") as f:
                    f.write("x")
                os.close(os.open(p / "c.tmp", os.O_CREAT | os.O_WRONLY))
                os.replace(p / "c.tmp", p / "d.json")
                self.assertEqual(set(WRITES), {"a.json", "b.log", "c.tmp", "d.json"})
                self.assertEqual(set(WRITES.values()), {self.id()})
                WRITES.clear()
                (p / "a.json").read_text(encoding="utf-8")
                self.assertEqual(WRITES, {})

    def test_khong_test_nao_ghi_vao_thu_muc_bot(self):
        self.assertEqual(WRITES, {}, "test phai ghi vao thu muc tam (xem docstring dau file)")


if __name__ == "__main__":
    unittest.main()
