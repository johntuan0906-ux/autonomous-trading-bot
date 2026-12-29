"""P0-1: adopt vi the dang mo THAT tren san khi bot khoi dong lai.

Ban cu (`turbo_demo.py`) chi `log.info("ke thua vi the san: ...")` roi KHONG ghi
vao `bot.portfolio.positions`. Hau qua: sau khi crash/restart (supervisor tu
restart sau 15s), bot quen mat vi the dang mo -> vong sau mo them 1 lenh nua cung
cap (gap doi risk) va vi the cu mat quan ly partial/BE/trail.

Module nay lam dung viec do:
  1. chuan hoa du lieu ccxt -> {symbol, direction, qty, entry}
  2. uu tien moc 1R da luu (`managed_state`) -> arm lai SL/TP dung chien luoc
  3. khong co state -> lay SL/TP dang TREO tren san (khong dung den)
  4. khong co gi -> tinh lai SL/TP bang ATR
  5. khong xac dinh duoc -> danh dau `unmanaged` + canh bao (KHONG im lang)
"""
from __future__ import annotations

import time

from managed_state import load_trade
from portfolio import Position
from risk import atr_levels
from trade_mgmt import dust_notional, new_trade, record_protection, trade_result

#: (27/11, B-075) Duong vao THAT tren san lech duong vao KE HOACH bao nhieu (tuong doi)
#: thi moi ghi lai `mt.entry`. Duoi nguong nay coi nhu trung (lam tron tick size).
ENTRY_RESYNC_PCT = 0.002


def fill_entry(order: dict) -> float:
    """Gia khop TRUNG BINH cua lenh market (ccxt: `average` -> `avgPrice` -> `price`).

    Tra 0.0 khi response khong co (TESTNET co luc tra `average=None` ngay sau khi khop)
    ⇒ nguoi goi giu gia KE HOACH; `adopt` se dong bo lai tu `entryPrice` o vong sau.
    """
    for k in ("average", "avgPrice", "price"):
        try:
            v = float((order or {}).get(k) or 0.0)
        except (TypeError, ValueError):
            v = 0.0
        if v > 0:
            return v
    return 0.0


def entry_fill(ex, symbol: str, order: dict, *, tries: int = 3, wait: float = 0.25) -> float:
    """Gia khop TRUNG BINH that cua lenh market vua gui; 0.0 = khong biet (nguoi goi giu gia ke hoach).

    (24/12, B-106) San demo tra loi lenh market khi CHUA kip khop (`average=None`): 19/21 lenh gan
    nhat mang gia KE HOACH vao nhat ky, trong khi khop that xau hon trung binh 0,48% => lai/lo trong
    so dep hon tren san. Hoi lai DUNG lenh do bang id, khong bao gio gui lenh moi.
    """
    px, oid = fill_entry(order), (order or {}).get("id")
    ask = getattr(getattr(ex, "_client", None), "fetch_order", None)
    if px > 0 or not oid or not callable(ask):
        return px
    for i in range(tries):
        if i:
            time.sleep(wait)
        try:
            got = ask(oid, symbol) or {}
        except Exception:  # noqa: BLE001 — lenh da vao roi, loi doc gia khong duoc lam hong viec dat SL/TP
            continue
        px = fill_entry(got) or px
        if px > 0 and got.get("status") != "open":
            break
    return px


def sync_entry(mt, entry: float, *, pct: float | None = None) -> bool:
    """Dong bo `mt.entry` theo gia vao THAT (giu nguyen `initial_sl`/`init_qty`).

    Vi sao (B-075): `ManagedTrade.entry` la GOC cua moi moc R/BE/partial (`risk_per_unit`
    = |entry - initial_sl|) va cua cot `r` trong journal. Truoc day no = gia KE HOACH
    (`lv["entry"]`) trong khi vi the khop gia khac (do that LIVE: MOG state `0.07926`
    vs san `0.07963` = 0,47%) ⇒ R sai theo, partial/BE kich hoat lech moc.
    Tra True neu CO sua.
    """
    try:
        new = float(entry or 0.0)
        old = float(getattr(mt, "entry", 0.0) or 0.0)
    except (TypeError, ValueError):
        return False
    if new <= 0:
        return False
    thr = ENTRY_RESYNC_PCT if pct is None else float(pct)
    if old > 0 and abs(new - old) <= thr * abs(old):
        return False
    mt.entry = new
    return True



def normalize(rows) -> list:
    """ccxt fetch_positions -> [{symbol, direction, qty, entry}] chi vi the dang mo."""
    out: list = []
    for p in rows or []:
        try:
            qty = abs(float(p.get("contracts") or 0))
        except (TypeError, ValueError, AttributeError):
            qty = 0.0
        if qty <= 0:
            continue
        sym = str(p.get("symbol") or "")
        if not sym:
            continue
        side = str(p.get("side") or "").lower()
        direction = "LONG" if side in ("long", "buy") else "SHORT"
        try:
            entry = float(p.get("entryPrice") or 0) or 0.0
        except (TypeError, ValueError):
            entry = 0.0
        out.append({"symbol": sym, "direction": direction, "qty": qty, "entry": entry})
    return out


# ---- B-092: vi the SAN DA TU DONG (SL/TP treo khop) ma so sach cua bot chua biet ----

EXIT_QTY_TOL = 0.02        # tong fill dong duoc thieu toi da 2% so voi qty bot dang giu
EXIT_TOUCH_PCT = 0.002     # gia khop cach SL/TP <= 0,2% (hoac vuot qua) = cham SL/TP
# (B-114) SL/TP chay theo gia mark thi gia KHOP co the chua toi moc: luc thuong lech 0,35% (p99).
EXIT_TOUCH_MARK_PCT = 0.005
SEEN_MARGIN_SEC = 120.0    # bu lech dong ho may/san + thoi gian goi API
FIRST_LOOK_SEC = 900.0     # lan soat dau tien sau khi khoi dong: nhin lai 15 phut
FILL_WINDOW_SEC = 6.9 * 86400   # Binance chi tra userTrades trong cua so 7 ngay
ABSENT_SEC = 600.0         # (B-119) vi the bien mat ma khong co lenh khop nao dong no: doi chung nay moi tin


def exit_fill(ex, sym: str, direction: str, qty: float, seen: float) -> dict | None:
    """Gia dong THAT (VWAP) cua vi the vua bien mat, doc tu fill san. None = chua du bang chung.

    Vi the bay gio = 0 nen di NGUOC tu fill moi nhat: gom fill dong cho du `qty`, dung lai khi
    gap fill MO vi the. Khong gioi han o "tu lan soat truoc" vi san co the khop SL nhieu dot
    (do that RIVER: 32,4 luc 17:22 roi 44,5 luc 03:44 hom sau). Lan chot 1 phan truoc do nam xa
    hon `qty` nen khong bi tinh lai. Fill moi nhat phai SAU `seen` (lan cuoi san con vi the),
    neu khong do la vong lenh CU -> None (KHONG suy dien).
    """
    client = getattr(ex, "_client", None)
    if client is None or qty <= 0:
        return None
    from reconcile import norm_fills
    side = "SELL" if direction == "LONG" else "BUY"
    # HEDGE: cung symbol co 2 phia -> chi lay fill cua DUNG phia (ONE-WAY tra 'BOTH').
    fills = norm_fills([
        r for r in (client.fetch_my_trades(sym, int((time.time() - FILL_WINDOW_SEC) * 1000),
                                           1000) or [])
        if str((r.get("info") or {}).get("positionSide") or "BOTH").upper()
        in ("BOTH", direction)])
    if not fills or fills[-1]["ts"] < seen * 1000:
        return None
    got = value = 0.0
    for f in reversed(fills):
        take = min(f["qty"], qty - got)
        if f["side"] != side or take <= 1e-9 * qty:
            break
        got += take
        value += take * f["price"]
    if got < qty * (1.0 - EXIT_QTY_TOL):
        return None
    return {"price": value / got, "ts": fills[-1]["ts"] / 1000.0, "qty": got}


def exit_want(mt) -> float:
    """Khoi luong san phai dong du. Bot chua chot phan nao -> DU khoi luong goc (`mt.qty` co the da bi
    ADOPT ha xuong theo san sau mot lan SL khop do)."""
    return float(mt.qty if mt.partial_done else max(mt.qty, mt.init_qty or 0.0))


def unproven_gone(bot, ex, payload: dict, rows) -> list:
    """(29/12, B-119) Cap co trong state ma lan doc nay KHONG thay, va cung khong co lenh khop nao dong no.

    Do that TESTNET 29/12 09:58: san khong tra so du + vi the trong ~3 phut ⇒ bot quen 4 lenh dang mo, du
    lich su khop (cung giay do van doc duoc) cho thay chua lenh nao bi dong. Bien mat lien tuc ABSENT_SEC
    (san go niem yet, testnet lam lai tu dau) thi chap nhan, mien la so du van doc duoc: so du cung mat
    la dich vu tai khoan dang hong, tin luc do la huy SL/TP cua vi the con mo.
    """
    live = {(p["symbol"], p["direction"]) for p in normalize(rows)}
    seen, was, now = getattr(bot, "_seen_live", None) or {}, getattr(bot, "_absent", None) or {}, time.time()
    bot._absent, out = {}, []
    for sym, st in (payload.get("trades") or {}).items():
        d = str(st.get("direction") or "").upper()
        if (sym, d) in live or not st.get("prot_ids"):      # chua tung co SL/TP = lenh vao chua khop
            continue
        first = bot._absent[sym] = was.get(sym, now)
        if now - first >= ABSENT_SEC and ex.fetch_balance_usdt() is not None:
            continue
        since = float(seen.get(sym) or payload.get("saved_ts") or now) - SEEN_MARGIN_SEC
        if exit_fill(ex, sym, d, exit_want(load_trade(sym, st)), since) is None:
            out.append(sym)
    return out


def exit_reason(mt, price: float, tol: float = EXIT_TOUCH_PCT) -> str:
    """'TP' / 'SL' theo gia khop that; khong cham moc nao -> 'CLOSE' (dong tay / nguon khac)."""
    sl, tp = float(mt.sl or 0), float(mt.tp or 0)
    s = 1.0 if str(mt.direction).upper() == "LONG" else -1.0
    if tp > 0 and s * (price - tp) >= -tol * tp:
        return "TP"
    if sl > 0 and s * (price - sl) <= tol * sl:
        return "SL"
    return "CLOSE"


def settle_vanished(bot, cfg, log) -> dict:
    """Vi the con trong so sach nhung SAN DA DONG -> ghi CLOSE + dem kill-switch DUNG 1 LAN.

    Vi sao (23/12, B-092): SL tren san khop roi gia BAT LAI -> `_monitor` (so gia hien tai voi
    SL) khong thay gi; vong ADOPT dinh ky xoa vi the khoi so sach trong IM LANG (khong CLOSE,
    khong dem thua) va `reconcile` chi ghi bu journal o lan khoi dong sau, cung khong dem.
    Do that TESTNET: RIVER 23/12 03:44 -4,18 USDT; 30 ngay co 9/26 lenh thua khong duoc dem;
    PENGU san dong 04:32 ma 04:55 bot moi biet.

    Phai du BA bang chung moi ket luan "da dong": (1) `fetch_positions` khong con vi the,
    (2) `position_qty` xac nhan 0 (None = khong doc duoc -> GIU), (3) co fill dong du khoi
    luong. Thieu mot -> giu nguyen so sach, vong sau thu lai (khong bao gio suy dien).

    Goi TRUOC `_monitor`: lenh san da dong la viec DA XAY RA nen phai vao chuoi thua truoc.
    KHONG gui lenh dong nao len san (chi huy chan SL/TP con lai). Tra {symbol: 'TP'|'SL'|'CLOSE'}
    hoac {"_error": ...} neu kill-switch trip ngay tai day.
    """
    ex = getattr(bot, "exchange", None)
    held = dict(getattr(getattr(bot, "portfolio", None), "positions", None) or {})
    if (not held or getattr(cfg, "dry_run", True) or getattr(ex, "dry_run", False)
            or not hasattr(ex, "fetch_positions") or not hasattr(ex, "position_qty")):
        return {}
    now = time.time()
    seen = dict(getattr(bot, "_seen_live", None) or {})     # sym -> lan cuoi san xac nhan CON MO
    last = float(getattr(bot, "_seen_check", None) or (now - FIRST_LOOK_SEC))
    gone: list = []
    try:
        rows = ex.fetch_positions(list(held))
        if not rows and str(getattr(ex, "last_error", "") or ""):
            return {}                     # API loi tra [] -> KHONG phai "da dong het"
        live = {(p["symbol"], p["direction"]) for p in normalize(rows)}
        for sym, pos in held.items():
            d = str(pos.direction).upper()
            if (sym, d) in live:
                seen[sym] = now
                continue
            since = seen.setdefault(sym, last)
            left = ex.position_qty(sym, direction=d)
            mt = bot.managed.get(sym)
            if left is None or abs(float(left)) > 0 or mt is None:
                continue
            fill = exit_fill(ex, sym, d, exit_want(mt), since - SEEN_MARGIN_SEC)
            if fill is None:
                log.warning("SAN DA DONG %s %s nhung chua doc duoc fill dong -> giu trong so "
                            "sach, thu lai vong sau", sym, d)
                continue
            gone.append((fill["ts"], sym, mt, fill))
    except Exception as e:  # noqa: BLE001
        log.warning("soat vi the san da dong loi (bo qua, vong sau thu lai): %s", str(e)[:160])
    bot._seen_live = {s: t for s, t in seen.items() if s in held}
    bot._seen_check = now
    gone.sort(key=lambda g: g[0])                   # dem dung thu tu THOI GIAN san khop
    popped: dict = {}
    for _ts, sym, _mt, _fill in gone:               # bo HET khoi so sach truoc khi ghi: neu lenh dau
        # lam trip + flatten thi khong gui lenh dong cho (va khong ghi FLATTEN sai gia) lenh sau
        popped[sym] = (bot.portfolio.positions.pop(sym, None), bot._seen_live.pop(sym, None))
    out: dict = {}
    err = None
    for ts, sym, mt, fill in gone:
        try:
            ex.cancel_symbol_orders(sym)            # chan SL/TP con lai = lenh mo coi
        except Exception as e:  # noqa: BLE001
            log.warning("huy lenh con lai %s loi: %s", sym, str(e)[:120])
        prev_qty = mt.qty
        try:
            mt.qty = fill["qty"]
            reason = exit_reason(mt, fill["price"], EXIT_TOUCH_MARK_PCT if getattr(
                ex, "protect_trigger", "last") == "mark" else EXIT_TOUCH_PCT)
            res = trade_result(mt, reason, fill["price"])
            err = bot._record_exit(sym, mt, fill["price"], reason, ts=ts) or err
        except Exception as e:  # noqa: BLE001  (vong ADOPT ke tiep se ghi bu + dem)
            mt.qty = prev_qty
            pos, seen_ts = popped.get(sym, (None, None))
            if pos is not None:
                bot.portfolio.positions[sym] = pos
            if seen_ts is not None:
                bot._seen_live[sym] = seen_ts
            log.exception("ghi CLOSE cho %s (san da dong) loi: %s", sym, e)
            continue
        log.warning("SAN DA DONG %s %s @ %.6g luc %s (%s, pnl=%s) -> da ghi CLOSE, "
                    "chuoi thua=%s", sym, mt.direction, fill["price"],
                    time.strftime("%H:%M:%S", time.localtime(ts)), reason, res["pnl"],
                    bot.kill.consec_losses)
        out[sym] = "TP" if res["won"] else reason
    return err or out


def _atr_levels_for(bot, sym: str, direction: str, entry: float, atr_fn) -> tuple:
    """Tinh SL/TP bang ATR. Tra (sl, tp, entry) — 0.0 neu khong tinh duoc."""
    a = (atr_fn(sym) if atr_fn else None) or {}
    try:
        atr = float(a.get("atr") or 0)
    except (TypeError, ValueError):
        atr = 0.0
    try:
        px = float(a.get("price") or entry or 0)
    except (TypeError, ValueError):
        px = 0.0
    if atr <= 0 or px <= 0:
        return 0.0, 0.0, entry
    lv = atr_levels(px, atr, direction, bot.cfg.sl_atr_mult, bot.cfg.tp_atr_mult)
    return float(lv["sl"]), float(lv["tp"]), float(entry or lv["entry"])


def _sym_in_ignore(sym: str, ignore: set) -> bool:
    """Cặp có nằm trong danh sách BỎ QUA không? Chấp nhận cả `BTW` lẫn `BTW/USDT:USDT`."""
    s = str(sym or "").upper()
    return bool(ignore) and (s in ignore or s.split("/")[0] in ignore)


def is_bot_state(state: dict | None) -> bool:
    """State trong `managed_state.json` la lenh DO BOT MO (`qty > 0` va co `strategy` ro rang)?"""
    if not isinstance(state, dict):
        return False
    try:
        qty = float(state.get("qty") or 0)
    except (TypeError, ValueError):
        qty = 0.0
    return qty > 0 and bool(str(state.get("strategy") or "").strip())


# ---- B-024: vi the "bui CHET" (khong the dong) — ghi lai de khoi lap lai moi vong ----

DUST_SKIP_PATH = "logs/dust_skip.json"


def dust_skip_path(path=None):
    """Duong dan file danh sach vi the bui da BO QUAN LY (mac dinh `logs/dust_skip.json`)."""
    import os
    from pathlib import Path
    return Path(str(path or os.environ.get("ATB_DUST_SKIP_PATH") or DUST_SKIP_PATH))


def load_dust_skip(path=None) -> set:
    """Tap symbol da bo quan ly vi khong the dong (qty qua nho so voi minNotional cua san).

    Doc loi/thieu file -> set() rong (fail-open: khong chan gi).
    """
    import json
    try:
        data = json.loads(dust_skip_path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return set()
    items = data.get("symbols") if isinstance(data, dict) else data
    return {str(s).strip().upper() for s in (items or []) if str(s).strip()}


def add_dust_skip(sym: str, why: str = "", path=None, now=None) -> dict:
    """Ghi 1 symbol vao danh sach bo quan ly (nguyen tu). Tra bao cao."""
    import json
    import time
    from pathlib import Path
    p = dust_skip_path(path)
    sym = str(sym or "").strip().upper()
    if not sym:
        return {"ok": False, "error": "thieu symbol"}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        data = {}
    if not isinstance(data, dict):
        data = {"symbols": list(data or [])}
    syms = [str(s).upper() for s in (data.get("symbols") or [])]
    why_map = dict(data.get("why") or {})
    if sym not in syms:
        syms.append(sym)
    why_map[sym] = str(why)[:200]
    data.update({"symbols": syms, "why": why_map,
                 "updated": float(now() if callable(now) else (now or time.time()))})
    try:
        Path(p).parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(p) + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)
        return {"ok": True, "path": str(p), "symbols": syms}
    except OSError as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:160]}


def adopt(bot, rows, *, atr_fn=None, managed=None, alert=None, skip_symbols=(),
          journal_fn=None, unclosed_fn=None, adopt_external: bool = True) -> dict:
    """Gan vi the san vao `bot.portfolio` + `bot.managed`; arm lai SL/TP khi can.

    Tra bao cao: {adopted, armed, unmanaged, skipped, ignored, external, errors}.

    `skip_symbols` (15/10): vi the do NGUOI DUNG/bot KHAC mo -> BO QUA HOAN TOAN (khong
    nap state, khong arm SL/TP, khong tinh vao slot). Truoc day chi co the "bo qua" khi
    cap do da nam trong `bot.portfolio` — tuc la vi the ngoai danh sach cap cua bot thi
    vo tinh duoc bo qua, con vi the TRONG danh sach thi bi adopt va bot se tu quan ly
    (dat SL/TP, chot loi, dong) — trai voi y muon nguoi van hanh.
    """
    ex = bot.exchange
    rep: dict = {"adopted": [], "armed": [], "unarmed": [], "unmanaged": [],
                 "skipped": [], "errors": [], "stale": [], "ignored": [],
                 "external": [], "journal_skip": [], "entry_fix": []}
    ignore = {str(s).strip().upper() for s in (skip_symbols or ()) if str(s).strip()}
    # (20/10) B-024: vi the bui "CHET" (notional < 5 USDT ⇒ san khong cho dong bang bat ky
    # lenh nao) da duoc bot BO QUAN LY ⇒ phai bo qua o day nua, neu khong moi vong adopt lai
    # keo no vao so sach ⇒ lap lai nghi thuc "dong that bai" mai mai (rac journal + re-arm).
    # (28/12, B-119) CHI khi no van la bui: danh sach nay khong bao gio tu xoa, cap nam trong do ve sau
    # co the co lenh MOI dang hoang (TESTNET: 5 cap ghi tu 03/12 van con trong danh sach quet) ⇒ bo
    # qua theo ten cap la bo roi vi the that.
    dust_skip = load_dust_skip()
    if dust_skip:
        rep["dust_skip"] = sorted(dust_skip)
    min_ntl = float(getattr(getattr(bot, "cfg", None), "min_notional_usdt", 0.0) or 0.0)
    live = normalize(rows)
    for p in live:
        sym, d, qty, entry = p["symbol"], p["direction"], p["qty"], p["entry"]
        if _sym_in_ignore(sym, ignore) or (
                _sym_in_ignore(sym, dust_skip) and dust_notional(qty, entry, min_ntl)):
            getattr(getattr(bot, "portfolio", None), "positions", {}).pop(sym, None)
            getattr(bot, "managed", {}).pop(sym, None)
            rep["ignored"].append(sym)
            continue
        # (29/12, B-124) Chieu NGUOC voi lenh cua bot = vi the cua nguon khac. Truoc day bot gan SL/TP cua lenh
        # cu cho no, huy cat lo cua ho roi dong luon.
        mine = str(getattr(bot.portfolio.positions.get(sym), "direction", "")
                   or ((managed or {}).get(sym) or {}).get("direction") or d).upper()
        if mine != d:
            rep["external"].append(sym)
            if not any((q["symbol"], q["direction"]) == (sym, mine) for q in live):    # HEDGE: hai phia cung mo duoc
                bot.portfolio.positions.pop(sym, None)
                ids = getattr(bot.managed.pop(sym, None), "prot_ids", None) or {}
                rep["stale"].append(sym)               # -> ghi bu CLOSE cua lenh cu tu fill san
                ex.cancel_ids(sym, ids.values())
            continue
        if sym in bot.portfolio.positions:
            rep["skipped"].append(sym)
            continue
        try:
            state = (managed or {}).get(sym)
            if not adopt_external and not is_bot_state(state):
                getattr(bot, "managed", {}).pop(sym, None)
                rep["external"].append(sym)
                continue
            if state is not None and float(state.get("qty") or 0) <= 0:
                # State 'xac': lenh cu da dong het (vi du XRP qty=0 sau khi chot so).
                # KHONG duoc dung lam moc 1R cho vi the MOI tren cung cap — co the la
                # lenh mo TAY cua nguoi dung; neu lay sl/tp cu (sat entry cu) thi bot
                # se 'dong' vi the do ngay khi vua adopt.
                state = None
            prot = ex.fetch_protection(sym) if hasattr(ex, "fetch_protection") else {}
            sl = tp = 0.0
            src = "none"
            mt = None
            if state:                                    # 1) moc 1R da luu -> chuan nhat
                mt = load_trade(sym, state)
                mt.qty = qty                             # qty THAT tren san la chuan
                if not mt.entry:
                    mt.entry = entry
                elif sync_entry(mt, entry):
                    # (27/11, B-075) state ghi gia KE HOACH (hoac gia cu) trong khi san tra
                    # `entryPrice` THAT ⇒ moi moc R/BE/partial lech theo. Dong bo lai GOC,
                    # giu `initial_sl` (moc rui ro da dat khi mo lenh).
                    rep["entry_fix"].append(sym)
                sl, tp = float(mt.sl or 0), float(mt.tp or 0)
                if sl > 0:
                    src = "state"
            if not sl and float(prot.get("sl") or 0) > 0:  # 2) SL dang treo tren san
                sl, src = float(prot["sl"]), "exchange"
            if not tp and float(prot.get("tp") or 0) > 0:
                tp = float(prot["tp"])
            if sl <= 0 or tp <= 0:                       # 3) tinh lai bang ATR
                a_sl, a_tp, entry = _atr_levels_for(bot, sym, d, entry, atr_fn)
                if sl <= 0:
                    sl = a_sl
                if tp <= 0:
                    tp = a_tp
                if sl > 0 and src == "none":
                    src = "atr"
            if entry <= 0:
                entry = sl
            pos = Position(sym, d, float(entry), float(qty), float(sl), float(tp))
            bot.portfolio.positions[sym] = pos
            if mt is None:
                mt = new_trade(sym, d, pos.entry, qty, sl or pos.entry, tp or pos.entry)
            bot.managed[sym] = mt      # luon nap vao de partial/BE/trail tiep tuc dung
            # (19/11, B-050) Vi the ADOPT sau restart: journal KHONG co OPEN cho no ⇒ khi
            # dong se sinh CLOSE "mo coi" (do that LIVE: OPEN=627 / CLOSE=705, 78 dong lech).
            # Ghi OPEN gia (`adopted=True`) de so sach khop va `perf_report` khong phai doan.
            # (26/11, B-073) NHUNG adopt chay lai moi lan restart / vong ADOPT dinh ky ⇒ vi the
            # giu nhieu ngay bi ghi OPEN lap (do that LIVE: ETH 0.016 @1708.79 co 7 ban ghi
            # 24-25/11). `unclosed_fn` = vi the nay DA co OPEN chua CLOSE ⇒ khong ghi lai.
            if journal_fn is not None:
                dup = False
                if unclosed_fn is not None:
                    try:
                        # (23/12, B-090) kem SL GOC: gia vao cua `mt` vua bi `sync_entry`
                        # ghi de theo san nen khong con so duoc voi gia ke hoach.
                        dup = bool(unclosed_fn(pair=sym, direction=d,
                                               qty=float(qty), entry=float(pos.entry),
                                               sl=float(getattr(mt, "initial_sl", 0) or 0)))
                    except Exception:  # noqa: BLE001
                        dup = False          # loi doc journal -> cu ghi nhu cu (khong chan nham)
                if dup:
                    rep.setdefault("journal_skip", []).append(sym)
                else:
                    try:
                        journal_fn(event="OPEN", pair=sym, direction=d, entry=pos.entry,
                                   qty=float(qty), sl=float(sl), tp=float(tp),
                                   strategy=str(getattr(mt, "strategy", "") or ""),
                                   adopted=True, reason="ADOPT")
                    except Exception:  # noqa: BLE001
                        pass
            rep["adopted"].append(sym)  # da vao portfolio -> MONITOR phan mem da quan ly
            # src 'state' -> arm lai cho khop chien luoc; 'atr' -> chua co bao ve nao.
            # src 'exchange' -> dang duoc bao ve, KHONG dung vao (tranh huy nham).
            if sl > 0 and tp > 0 and src in ("state", "atr"):
                try:
                    res = ex.stop_tp_orders(sym, d, qty, sl, tp, cid_prefix="adopt")
                    record_protection(mt, res)     # luu id -> doi soat moi vong sau nay
                    rep["armed"].append(sym)
                except Exception as e:  # noqa: BLE001
                    # Thuc te gap: demo tra -4045 "Reach max stop order limit" cho MOI
                    # lenh stop (du khong con lenh treo nao) -> khong arm duoc tren san.
                    # Vi the KHONG duoc coi la loi chet: vi the van nam trong portfolio +
                    # managed nen `bot._monitor` (SL/TP phan mem) van dong dung luc. Nhung
                    # phai bao dong ro de nguoi van hanh biet dang chay khong co SL tren san.
                    rep["unarmed"].append(sym)
                    if alert:
                        alert(f"CANH BAO: KHONG dat duoc SL/TP TREN SAN cho {sym} "
                              f"({str(e)[:90]}) — dang duoc bao ve bang MONITOR phan mem "
                              "(chi hoat dong khi bot chay). Kiem tra lai khi san cho phep.")
            if sl <= 0:
                rep["unmanaged"].append(sym)
                if alert:
                    alert(f"CANH BAO: vi the {sym} {d} qty={qty} KHONG xac dinh duoc SL "
                          f"— kiem tra tay tren san ngay!")
        except Exception as e:  # noqa: BLE001
            rep["errors"].append(f"{sym}: {str(e)[:120]}")
    # Don state 'xac': symbol co state trong managed_state nhung KHONG con vi the nao
    # tren san (vi du XRP qty=0 sau khi chot so het). Neu de lai, ms_save giu mai ->
    # file phinh + `positions.py` bao nham la "bot dang quan ly".
    # (29/12, B-119) Lam SAU khi don `portfolio`: vi the chua duoc san xac nhan la 0 thi giu CA ban ghi nay.
    # Mat no la mat chien luoc + SL goc ⇒ vong ADOPT sau coi vi the la cua nguon khac.
    keep = set(rep["adopted"]) | set(rep["skipped"])
    # (09/10) Don CA `bot.portfolio`: state co the mang tu phien DEMO sang LIVE (hoac vi the
    # da dong khi bot khong chay) ⇒ portfolio giu symbol KHONG con tren san ⇒ moi vong sau
    # deu `SKIP_OPEN` ⇒ bot KHONG BAO GIO vao lenh (da gap that 09/10 16:59: SOL/XRP/AVAX
    # ket o SKIP_OPEN). Chi xoa khi san XAC NHAN qty=0; doc loi/None ⇒ GIU (fail-safe).
    for sym in list(getattr(getattr(bot, "portfolio", None), "positions", {}) or {}):
        if sym in keep:
            continue
        _pos = (getattr(bot, "portfolio", None).positions or {}).get(sym)
        try:
            # (20/10) Doc DUNG PHIA cua vi the dang giu trong so sach: HEDGE co 2 dong
            # LONG/SHORT cho CUNG symbol, doc nham phia ⇒ xoa vi the dang MO tren san.
            q = (ex.position_qty(sym, direction=getattr(_pos, "direction", None))
                 if hasattr(ex, "position_qty") else None)
        except Exception:  # noqa: BLE001
            q = None
        if q is not None and abs(float(q)) == 0:
            bot.portfolio.positions.pop(sym, None)
            # (13/10) Vi the DA DONG tren san -> don lenh dieu kien con lai.
            # Truong hop that: SL tren san khop truoc -> chan TP con lai thanh MO COI
            # vinh vien, vi `cancel_all_orders` KHONG huy duoc lenh o Algo Order API.
            # Day chinh la nguon lam tai khoan cham tran stop-order (`-4045`).
            try:
                if hasattr(ex, "cancel_symbol_orders"):
                    ex.cancel_symbol_orders(sym)
                    rep.setdefault("cleaned", []).append(sym)
            except Exception as e:  # noqa: BLE001
                rep["errors"].append(f"cleanup {sym}: {str(e)[:100]}")
            rep["stale"].append(sym)
        else:
            keep.add(sym)
    for sym in list(getattr(bot, "managed", {})):
        if sym not in keep:
            bot.managed.pop(sym, None)
            if sym not in rep["stale"]:
                rep["stale"].append(sym)
    return rep
