"""Tom tat log cua hai bot trong mot lan chay. CHI DOC file: khong goi san, khong ghi gi.

    python tom_tat_log.py                           # 6 gio gan nhat, ca hai bot
    python tom_tat_log.py --tu "2026-12-27 19:17"   # tu lan kiem tra truoc
    python tom_tat_log.py --tu 19:17 --bot testnet

Vi sao co: `tools/ops.py` cho biet bot con song va co loi khong, nhung khong tra loi duoc "vi sao chua vao
lenh", "co lenh moi khong", "cat lo co bi mat khong". Truoc day moi lan kiem tra lai viet script trong thu
muc tam roi mat. Y tuong "script doc du lieu, chi in ket luan" lay tu mksglu/context-mode.
"""
from __future__ import annotations

import argparse
import ast
import ctypes
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

GOC = Path(__file__).resolve().parents[4]
BOT = {"testnet": GOC / "autonomous-trading-bot", "live": GOC / "atb-live"}
NHIP_TOI_DA = 900        # giay; cung nguong voi tools/ops.py
DONG = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ (\w+) (.*)")
VONG = re.compile(r"round (\d+) monitor=(.*?) -> (\[.*\])\s*$")
TIN = re.compile(r"TIN TUC: diem (-?[\d.]+)")
ADOPT = re.compile(r"KHONG-arm-duoc-tren-san=\[(.*?)\] chua-bao-ve=\[(.*?)\].*?errors=\[(.*?)\]")
# Canh bao thuong gap, khong phai su co. ADOPT duoc xet rieng vi no chua ca danh sach vi the chua co cat lo.
QUEN = re.compile(r"MONITOR-ONLY|TIN TUC|ADOPT|COUNCIL")
NGHIA = {"BLOCKED_SENT": "bo loc tin tuc chan", "NO_TRADE": "khong du dieu kien vao", "WAIT": "tin hieu yeu",
         "SKIP_OPEN": "cap do dang co vi the", "SKIP_SCORECARD": "bang diem chan",
         "SKIP_VOL": "bien dong qua manh", "BLOCKED_STRAT": "chien luoc dang bi cam",
         "SKIP_RISK": "cham tran tong rui ro", "COOLDOWN": "dang trong thoi gian nghi"}


def moc(chuoi: str) -> float:
    """'HH:MM' (hom nay, hoac hom qua neu gio do chua toi), 'DD/MM HH:MM' hay 'YYYY-MM-DD HH:MM[:SS]'."""
    s = chuoi.strip()
    nay = time.localtime()
    for dang, them in (("%Y-%m-%d %H:%M:%S", ""), ("%Y-%m-%d %H:%M", ""), ("%Y %d/%m %H:%M", "%d " % nay.tm_year),
                       ("%Y-%m-%d %H:%M", time.strftime("%Y-%m-%d ", nay))):
        try:
            t = time.mktime(time.strptime(them + s, dang))
        except ValueError:
            continue
        if t > time.time() and len(s) <= 5:          # chi co gio: la gio do cua hom qua
            t -= 86400
        elif t > time.time() and them.startswith("%d " % nay.tm_year):      # chi co ngay/thang: la nam ngoai
            t = time.mktime(time.strptime("%d " % (nay.tm_year - 1) + s, dang))
        return t
    raise SystemExit("khong hieu moc thoi gian: %r" % chuoi)


def ten_exe(pid) -> str:
    """Ten file .exe cua tien trinh dang chay; '' neu pid da tat. (pid co the bi may cap lai cho chuong trinh khac.)"""
    try:
        k = ctypes.WinDLL("kernel32")
        k.OpenProcess.restype = ctypes.c_void_p
        h = ctypes.c_void_p(k.OpenProcess(0x1000, False, int(pid or 0)))
        if not h.value:
            return ""
        try:
            ma, n, ten = ctypes.c_ulong(), ctypes.c_ulong(1024), ctypes.create_unicode_buffer(1024)
            if not k.GetExitCodeProcess(h, ctypes.byref(ma)) or ma.value != 259:
                return ""
            k.QueryFullProcessImageNameW(h, 0, ten, ctypes.byref(n))
            return ten.value.rsplit("\\", 1)[-1].lower()
        finally:
            k.CloseHandle(h)
    except Exception:  # noqa: BLE001
        return ""


def doc_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def nguong_tin(d: Path) -> tuple:
    """(chan MUA khi diem duoi, chan BAN khi diem tren). Chi lay dung hai dong nay, khong doc khoa API trong .env."""
    v = {"BLOCK_LONG_BELOW": -0.5, "BLOCK_SHORT_ABOVE": 0.5}      # mac dinh trong config.py
    try:
        for ln in (d / ".env").read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"\s*(BLOCK_LONG_BELOW|BLOCK_SHORT_ABOVE)\s*=\s*[\"']?(-?[\d.]+)", ln)
            if m:
                v[m[1]] = float(m[2])
    except OSError:
        pass
    return v["BLOCK_LONG_BELOW"], v["BLOCK_SHORT_ABOVE"]


def ngan(pair) -> str:
    return str(pair or "?").split("/")[0]


def nhom(ds: list, toi_da: int = 6) -> list:
    """Gop cac dong chi khac nhau con so. `ds` = [(gio, dong)]."""
    g: dict = defaultdict(list)
    for gio, x in ds:
        g[re.sub(r"\d+(\.\d+)?", "#", x)[:90]].append((gio, x))
    out = ["%s%s %s" % (v[-1][0], " (%d lan)" % len(v) if len(v) > 1 else "", v[-1][1][:190])
           for v in sorted(g.values(), key=len, reverse=True)]
    return out[:toi_da] + (["... con %d kieu khac" % (len(out) - toi_da)] if len(out) > toi_da else [])


def doc_log(p: Path, t0: float) -> dict:
    s0 = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t0))
    r: dict = {"muc": Counter(), "loi": [], "canh": [], "rearm": [], "mark": 0, "adopt": [], "vong": [], "mon": [],
               "st": Counter(), "cap": defaultdict(set), "ly_do": defaultdict(Counter), "tin": [], "tin_cu": [], "gs": [], "tb": 0}
    cur = ""
    try:
        txt = p.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        r["loi"].append(("--:--", "khong doc duoc log: %s" % e))
        return r
    for ln in txt.splitlines():
        m = DONG.match(ln)
        if not m:
            q = re.search(r"\[supervisor\].*?(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", ln)
            if q and q[1] >= s0:
                r["gs"].append(re.sub(r"SYMBOLS=.*?(?= \w+=|\)|$)", "", ln.strip())[:150])
            if cur >= s0 and ln.startswith("Traceback"):
                r["tb"] += 1
            continue
        cur, muc, x = m[1], m[2], m[3]
        gio = "%s/%s %s" % (cur[8:10], cur[5:7], cur[11:16])
        t = TIN.search(x)
        if t:
            r["tin" if cur >= s0 else "tin_cu"].append((gio, float(t[1])))
        if cur < s0:
            continue
        r["muc"][muc] += 1
        if "RE-ARM" in x:
            r["rearm"].append((gio, x))
        elif "khong doc duoc gia mark" in x:
            r["mark"] += 1
        elif muc in ("ERROR", "CRITICAL"):
            r["loi"].append((gio, x))
        elif muc == "WARNING" and not QUEN.search(x):
            r["canh"].append((gio, x))
        a = ADOPT.search(x)
        if a and any(g.strip() for g in a.groups()):
            r["adopt"].append((gio, x))
        v = VONG.match(x)
        if not v:
            continue
        r["vong"].append(time.mktime(time.strptime(cur, "%Y-%m-%d %H:%M:%S")))
        if v[2] != "{}":
            r["mon"].append((gio, v[2]))
        try:
            ds = [(e.get("symbol"), e.get("status"), e.get("reason")) for e in ast.literal_eval(v[3])]
        except (ValueError, SyntaxError):
            ds = [(a, b, None) for a, b in re.findall(r"'symbol': '([^']+)', 'status': '([A-Z_]+)'", v[3])]
        for cap, st, vi in ds:
            r["st"][st] += 1
            r["cap"][st].add(ngan(cap))
            r["ly_do"][st][re.sub(r"[+-]?\d+(\.\d+)?", "#", str(vi))[:70] if vi else ""] += 1
    return r


def doc_lenh(p: Path, t0: float) -> tuple:
    """(lenh trong cua so, lan vao gan nhat tu truoc toi nay)."""
    moi, cuoi = [], None
    try:
        dong = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return moi, cuoi
    for ln in dong:
        if '"OPEN"' not in ln and '"CLOSE"' not in ln and '"PARTIAL"' not in ln:
            continue
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if e.get("event") not in ("OPEN", "CLOSE", "PARTIAL"):
            continue
        if e["event"] == "OPEN":
            cuoi = e
        if float(e.get("ts") or 0) >= t0:
            moi.append(e)
    return moi, cuoi


def gio_cua(ts) -> str:
    return time.strftime("%d/%m %H:%M", time.localtime(float(ts or 0)))


def bao_cao(ten: str, d: Path, t0: float) -> list:
    """In phan cua mot bot, tra ve danh sach dieu can xem."""
    can: list = []
    hb, rs = doc_json(d / "logs/heartbeat.json"), doc_json(d / "logs/risk_state.json")
    vi_the = len(doc_json(d / "logs/managed_state.json").get("trades") or {})
    try:
        gs = int((d / "logs/.supervisor.lock").read_text().strip())
    except (OSError, ValueError):
        gs = 0
    song = {n: "python" in ten_exe(p) for n, p in (("bot", hb.get("pid")), ("giam sat", gs))}
    nhip = time.time() - float(hb.get("ts") or 0)
    can += ["%s khong chay" % n for n, ok in song.items() if not ok]
    if nhip > NHIP_TOI_DA:
        can.append("nhip tim cu %d phut" % (nhip // 60))
    if rs.get("tripped"):
        can.append("kill-switch dang ngat (%s)" % rs.get("reason"))
    quen = doc_json(d / "logs/orders_snapshot.json").get("forgotten") or []       # watch_regress ghi moi 10 phut
    if quen:
        can.append("bot da QUEN %d vi the dang mo (%s)" % (len(quen), ", ".join(ngan(s) for s in quen)))
    print("== %s: bot %s %s, giam sat %s %s | nhip %d giay | vong %s (%s) | von %s | bot giu %d vi the | chuoi thua %s"
          % (ten.upper(), hb.get("pid"), "chay" if song["bot"] else "TAT", gs, "chay" if song["giam sat"] else "TAT",
             nhip, hb.get("round"), hb.get("phase"), hb.get("equity", "-"), vi_the, rs.get("consec_losses", "-")))

    r = doc_log(d / "logs/turbo_err.log", t0)
    khoang = [b - a for a, b in zip(r["vong"], r["vong"][1:])]
    print("  log: %s | %d vong quet, cach nhau lau nhat %s giay"
          % (", ".join("%s %d" % x for x in r["muc"].most_common()) or "khong co dong nao", len(r["vong"]),
             int(max(khoang)) if khoang else "-"))
    if khoang and max(khoang) > NHIP_TOI_DA:
        can.append("co luc %d phut khong quet" % (max(khoang) // 60))
    for nhan, ds, noi in (("LOI", r["loi"], "%d dong loi"), ("CAT LO phai dat lai", r["rearm"], "%d lan phai dat lai cat lo/chot loi"),
                          ("VI THE CHUA DUOC BAO VE", r["adopt"], "%d lan bao vi the chua co cat lo"),
                          ("theo doi vi the", r["mon"], "%d vong co bien dong vi the"), ("canh bao khac", r["canh"], "")):
        for x in nhom(ds):
            print("  ! %s: %s" % (nhan, x))
        if ds and noi:
            can.append(noi % len(ds))
    if r["mark"]:
        can.append("%d lan khong doc duoc gia mark" % r["mark"])
    if r["tb"]:
        can.append("%d traceback" % r["tb"])
    for x in r["gs"][-4:]:
        print("  khoi dong:", x)
    if r["tin"]:
        v = [b for _, b in r["tin"]]
        mua, ban = nguong_tin(d)
        chan = "MUA" if v[-1] < mua else "BAN" if v[-1] > ban else ""
        lan = [g for g, b in r["tin_cu"] + r["tin"] if mua <= b <= ban]
        print("  tin tuc: gan nhat %+.2f luc %s, trong khoang %+.2f den %+.2f (%d lan doc); chan MUA duoi %+.2f, chan BAN tren %+.2f => %s"
              % (v[-1], r["tin"][-1][0], min(v), max(v), len(v), mua, ban,
                 "dang chan %s, lan cuoi khong chan: %s" % (chan, lan[-1] if lan else "khong co trong log") if chan else "khong chan chieu nao"))

    moi, cuoi = doc_lenh(d / "logs/journal.jsonl", t0)
    for e in moi[-12:]:
        print("  LENH %s %s %s %s vao=%s%s" % (gio_cua(e["ts"]), e["event"], e.get("direction"), ngan(e.get("pair")), e.get("entry"),
              "" if e["event"] == "OPEN" else " ra=%s lai/lo=%s r=%s ly do=%s" % (e.get("exit_price"), e.get("pnl"), e.get("r"), e.get("reason"))))
    if not moi:
        print("  lenh moi: khong | lan vao gan nhat:", "%s %s %s" % (gio_cua(cuoi["ts"]), cuoi.get("direction"), ngan(cuoi.get("pair")))
              if cuoi else "chua co")
    if r["st"]:
        print("  ket qua xet tung cap (cong ca %d vong):" % len(r["vong"]))
    for st, n in r["st"].most_common():
        cap = sorted(r["cap"][st])
        vi = ["%s %d%%" % (a, 100 * b // n) for a, b in r["ly_do"][st].most_common(2) if a]
        print("    %-15s%5d luot, %d cap%s | %s" % (st, n, len(cap), " (%s)" % ", ".join(cap) if len(cap) <= 5 else "",
              ": ".join(x for x in (NGHIA.get(st), "; ".join(vi) if st != "SKIP_OPEN" else "") if x)))
    return can


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Tom tat log hai bot (chi doc)")
    ap.add_argument("--tu", help="moc bat dau: 'HH:MM', 'DD/MM HH:MM' hoac 'YYYY-MM-DD HH:MM'")
    ap.add_argument("--gio", type=float, default=6.0, help="so gio gan nhat khi khong co --tu (mac dinh 6)")
    ap.add_argument("--bot", choices=("testnet", "live", "ca-hai"), default="ca-hai")
    a = ap.parse_args(argv)
    t0 = moc(a.tu) if a.tu else time.time() - a.gio * 3600
    print("BAY GIO %s | xet tu %s" % (time.strftime("%d/%m %H:%M:%S"), time.strftime("%d/%m %H:%M", time.localtime(t0))))
    for ten, d in BOT.items():
        if a.bot in (ten, "ca-hai"):
            can = bao_cao(ten, d, t0)
            print("  => %s" % ("CAN XEM: " + "; ".join(can) if can else "BINH THUONG"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
