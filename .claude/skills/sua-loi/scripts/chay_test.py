"""Chay bo test cua bot theo nhieu phan song song, chi in phan hong. Log day du nam trong thu muc tam.

    python chay_test.py                                  # ca bo
    python chay_test.py test_p0_safety test_ops_tools    # vai module
    python chay_test.py --thu-muc D:/ban_sao             # tren mot ban sao cua bot

Ma thoat: 0 = xanh het, 1 = co test hong hoac co phan khong chay xong, 2 = goi sai.
Khong chay trong `atb-live`: bo test co the ghi vao logs cua bot tien that.
Y tuong "chi in phan hong, ban day du de trong file" lay tu rtk-ai/rtk; khac o cho khong doi noi dung loi.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

GOC = Path(__file__).resolve().parents[4]
# Bay "test khong duoc ghi vao thu muc that" (B-107) chi thay nhung gi xay ra trong CUNG tien trinh, nen phai gan vao
# cuoi moi phan. Chay no rieng mot minh thi luon xanh ma khong kiem duoc gi.
BAY = "test_zz_khong_ghi_that"
RIENG = ("test_colab_quant_pack",)      # tu gioi han 120 giay nen hong oan khi may dang ban: chay sau cung, mot minh
CO = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)


def chia(ds: list, n: int) -> list:
    """Chia file thanh n phan gan bang nhau theo kich thuoc (xep kieu ran bo)."""
    phan: list = [[] for _ in range(n)]
    for i, f in enumerate(sorted(ds, key=lambda p: -p.stat().st_size)):
        phan[i % n if (i // n) % 2 == 0 else n - 1 - i % n].append("tests." + f.stem)
    return [p for p in phan if p]


def chay(nhan: str, mods: list, d: Path, ra: Path, han: float) -> dict:
    log, t0 = ra / ("%s.log" % nhan), time.time()
    with open(log, "w", encoding="utf-8") as w:
        p = subprocess.Popen([sys.executable, "-B", "-m", "unittest", *mods], cwd=d, stdin=subprocess.DEVNULL,
                             stdout=w, stderr=subprocess.STDOUT, creationflags=CO)
        try:
            rc = p.wait(timeout=han)
        except subprocess.TimeoutExpired:
            rc = None           # chi dung cay tien trinh do chinh script nay mo
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, creationflags=CO)
    txt = log.read_text(encoding="utf-8", errors="replace")
    q, k = re.findall(r"^Ran (\d+) tests? in", txt, re.M), re.findall(r"skipped=(\d+)", txt)
    return {"nhan": nhan, "mods": mods, "rc": rc, "ran": int(q[-1]) if q else None, "skip": int(k[-1]) if k else 0,
            "hong": tach_hong(txt), "giay": time.time() - t0, "duoi": txt[-400:].strip()}


def tach_hong(txt: str) -> list:
    """[(ten test hong, vet loi)] tu log cua unittest."""
    ra = []
    for khoi in txt.split("=" * 70 + "\n")[1:]:
        dau, _, than = khoi.partition("-" * 70 + "\n")
        if dau.startswith(("FAIL: ", "ERROR: ")):
            ra.append((dau.splitlines()[0], than.split("-" * 70)[0].strip()))
    return ra


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    ap = argparse.ArgumentParser(description="Chay test song song, chi in phan hong")
    ap.add_argument("module", nargs="*", help="ten module trong tests/ (bo trong = ca bo)")
    ap.add_argument("--thu-muc", type=Path, default=GOC / "autonomous-trading-bot")
    ap.add_argument("--phan", type=int, default=max(1, min(4, (os.cpu_count() or 2) // 2)))
    ap.add_argument("--han", type=float, default=540, help="giay toi da cho moi phan")
    a = ap.parse_args(argv)
    d = a.thu_muc.resolve()
    if "atb-live" in (x.lower() for x in d.parts):
        print("KHONG chay test trong atb-live. Hay chay tren ban sao dat ngoai thu muc do.")
        return 2
    co = {f.stem: f for f in d.glob("tests/test_*.py")}
    can = [re.sub(r"^tests[./\\]|\.py$", "", m) for m in a.module] or [m for m in co if m != BAY]
    thieu = [m for m in can if m not in co]
    if thieu or not can:
        print("khong co module: %s" % (", ".join(thieu) or "thu muc %s khong co test" % d))
        return 2
    rieng = [m for m in can if m in RIENG]
    bay = ["tests." + BAY] if BAY in co and BAY not in can else []
    so_bay = len(re.findall(r"^\s+def test_", co[BAY].read_text(encoding="utf-8"), re.M)) if bay else 0
    ra, t0 = Path(tempfile.mkdtemp(prefix="chay_test_")), time.time()
    kq = []
    with ThreadPoolExecutor(a.phan) as ex:
        viec = [ex.submit(chay, "phan%d" % i, m + bay, d, ra, a.han)
                for i, m in enumerate(chia([co[m] for m in can if m not in rieng], a.phan), 1)]
        kq += [f.result() for f in as_completed(viec)]
    kq += [chay(m, ["tests." + m] + bay, d, ra, a.han) for m in sorted(rieng)]

    hong, dang = [h for r in kq for h in r["hong"]], []
    for r in kq:
        if r["rc"] is None:
            dang.append("%s qua %d giay nen bi dung (%s)" % (r["nhan"], a.han, ", ".join(r["mods"])[:200]))
        elif r["ran"] is None or (r["rc"] and not r["hong"]):
            dang.append("%s khong chay xong, ma thoat %s: ...%s" % (r["nhan"], r["rc"], r["duoi"][-300:]))
    xanh = not hong and not dang
    print("%s: %d test, bo qua %d, hong %d | %d module, %d giay | log: %s"
          % ("XANH" if xanh else "DO", sum(r["ran"] or 0 for r in kq) - so_bay * max(0, sum(r["ran"] is not None for r in kq) - 1),
             sum(r["skip"] for r in kq),
             len(hong), len(can) + len(bay), time.time() - t0, ra))
    for x in dang:
        print("  ! " + x)
    for ten, vet in hong[:12]:
        print("  " + ten)
        for ln in vet.splitlines()[-5:]:
            print("      " + ln[:220])
    if len(hong) > 12:
        print("  ... con %d test hong nua:" % (len(hong) - 12), "; ".join(t for t, _ in hong[12:])[:1500])
    return 0 if xanh else 1


if __name__ == "__main__":
    raise SystemExit(main())
