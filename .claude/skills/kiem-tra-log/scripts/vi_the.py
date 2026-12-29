"""Vi the that tren san kem lenh cat lo / chot loi. CHI DOC: khong dat, khong huy, khong ghi file.

    python vi_the.py                # TESTNET
    python vi_the.py --bot live     # LIVE (van chi doc)

Vi sao co: `positions.py` khong cho thay lenh cat lo, `tools/orders_audit.py` khong cho thay lai/lo. Tai khoan
TESTNET con co nguon khac giao dich; co luc nguon do gan them lenh dung (ma `q13g...`) vao vi the cua bot.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
GOC = Path(__file__).resolve().parents[4]
BOT = {"testnet": GOC / "autonomous-trading-bot", "live": GOC / "atb-live"}
MA_BOT = "glow"          # ma lenh do bot dat bat dau bang chu nay


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Vi the va lenh bao ve tren san (chi doc)")
    ap.add_argument("--bot", choices=tuple(BOT), default="testnet")
    ten = ap.parse_args(argv).bot
    d = BOT[ten]
    sys.path.insert(0, str(BOT["testnet"]))
    from tools import orders_audit as A

    def so_sach() -> set:
        try:
            return {A.to_raw_symbol(k) for k in json.loads((d / "logs/managed_state.json").read_text(encoding="utf-8"))["trades"]}
        except Exception:  # noqa: BLE001
            return set()

    cho = A.ban_until(d) - time.time()
    if cho > 0:
        print("san dang chan IP them %d phut, khong goi san de khong keo dai lenh chan" % (cho // 60 + 1))
        return 2
    truoc = so_sach()        # doc truoc va sau khi goi san: lenh vua mo / vua dong giua chung khong phai bi quen
    try:
        san = A.build_client(A.read_env(d / ".env"), ten == "live")
        san.timeout = 15000
        vt = {A.to_raw_symbol(p["symbol"]): p for p in san.fetch_positions() if float(p.get("contracts") or 0)}
        lenh = [o for o in (san.fapiPrivateGetOpenAlgoOrders({}) or [])
                if str(o.get("algoStatus") or "NEW").upper() in ("NEW", "WORKING", "PENDING")]
    except Exception as e:  # noqa: BLE001 - thong bao loi mang co the kem chu ky trong dia chi, nen cat bo
        print("khong doc duoc san: %s %s" % (type(e).__name__, re.sub(r"\?\S+", "?...", str(e))[:160]))
        return 1
    cua_bot = so_sach()

    can, tong = [], {True: 0.0, False: 0.0}
    print("%s %s: %d vi the (%d cua bot), %d lenh dieu kien dang cho"
          % (time.strftime("%H:%M:%S"), ten.upper(), len(vt), len(cua_bot & set(vt)), len(lenh)))
    for s, p in sorted(vt.items(), key=lambda x: (x[0] not in cua_bot, x[0])):
        bot, lai = s in cua_bot, float(p.get("unrealizedPnl") or 0)
        tong[bot] += lai
        ds = sorted((o for o in lenh if o.get("symbol") == s), key=lambda o: str(o.get("orderType")))
        quen = (not bot and s not in truoc and float(p["contracts"]) * float(p.get("entryPrice") or 0) >= 5
                and any(str(o.get("clientAlgoId")).startswith(MA_BOT) for o in ds))
        print("  %-5s%-13s%-6s%10g @ %-10g lai/lo %+8.2f | %s" % (
            "BOT" if bot else "QUEN" if quen else "khac", s, p.get("side"), float(p["contracts"]), float(p.get("entryPrice") or 0), lai,
            "; ".join("%s %s [%s] %s" % (str(o.get("orderType")).replace("_MARKET", ""), o.get("triggerPrice"),
                                         "mark" if "MARK" in str(o.get("workingType")) else "last", str(o.get("clientAlgoId"))[:6])
                      for o in ds) or "khong co lenh"))
        if quen:
            can.append("%s con SL/TP cua bot nhung so sach khong ghi: bot da QUEN lenh nay" % s)
        if bot and not any(str(o.get("orderType")).startswith("STOP") for o in ds):
            can.append("%s cua bot KHONG CO CAT LO" % s)
        la = [str(o.get("clientAlgoId"))[:6] for o in ds if not str(o.get("clientAlgoId")).startswith(MA_BOT)]
        if bot and la:
            can.append("%s cua bot co lenh la (%s)" % (s, ", ".join(la)))
    can += ["%s con vi the trong so cua bot nhung tren san khong co" % s for s in sorted(cua_bot - set(vt))]
    can += ["lenh khong kem vi the: %s %s" % (o.get("symbol"), o.get("orderType")) for o in lenh if o.get("symbol") not in vt]
    print("  lai/lo dang treo: bot %+.2f, nguon khac %+.2f" % (tong[True], tong[False]))
    print("  => %s" % ("CAN XEM: " + "; ".join(can) if can else "BINH THUONG"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
