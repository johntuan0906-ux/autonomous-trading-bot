"""Autonomous loop: scan -> score -> rank -> risk-size -> execute -> monitor."""
from __future__ import annotations

import logging
import time

from config import Settings
from exchange import BinanceFutures, order_rejected
from indicators import technical_score
from journal import log_trade
from portfolio import PortfolioManager, Position
from position_sync import add_dust_skip, entry_fill
from ranking import Candidate, rank_markets, sentiment_veto
from risk import KillSwitch, atr_levels, position_size
from sentiment import SentimentCache
from trade_mgmt import (ManagedTrade, new_trade, manage_trade, trade_result,
                        record_protection)

log = logging.getLogger("bot")
SENT_REVERSAL = 0.7
# (20/10) B-024: so lan toi da thu dong mot vi the "bui" truoc khi BO QUAN LY.
DUST_MAX_FAILS = 3
DUST_LEFT = -1.0        # `_send_close`: phan du qua nho, khong lenh nao dong duoc (B-118)


class TradingBot:
    def __init__(self, settings=None, exchange=None):
        self.cfg = settings or Settings()
        self.exchange = exchange or BinanceFutures(
            self.cfg.api_key, self.cfg.api_secret, self.cfg.testnet, self.cfg.dry_run,
            protect_trigger=getattr(self.cfg, "protect_trigger", None))
        self.portfolio = PortfolioManager(self.cfg.max_positions, self.cfg.allow_hedge_opposite)
        self.kill = KillSwitch(self.cfg.max_daily_loss_pct, self.cfg.max_atr_pct,
                               self.cfg.max_consecutive_errors, self.cfg.balance_usdt)
        # (22/10) Cho phep TU GO kill-switch sau N gio (0 = tat) — chong "trip roi ket im".
        # (28/12, B-115) CHI TESTNET: LIVE (tien that) khong bao gio tu go theo gio.
        self.kill.auto_reset_hours = float(
            getattr(self.cfg, "kill_auto_reset_hours", 0.0) or 0.0
        ) if getattr(self.cfg, "testnet", False) else 0.0
        # (23/12, B-095) DD ngay theo PnL cua bot, khong theo bien dong vi/nap-rut.
        self.kill.bot_only_dd = bool(getattr(self.cfg, "kill_bot_only_dd", True))
        self.sentiment = SentimentCache(self.cfg.sentiment_cache_sec)
        self.balance = self.cfg.balance_usdt
        # P0-6: `balance` = tran size (BALANCE_USDT), `equity` = tai san THAT tren san.
        # DD/kill-switch PHAI dung `equity`, neu dung `balance` thi tran lo sai hoan toan.
        self.equity = self.cfg.balance_usdt
        # (28/12, B-117) False = hai so tren van la so cau hinh, chua doc duoc von that lan nao.
        self.equity_known = bool(self.cfg.dry_run)
        self.managed: dict[str, ManagedTrade] = {}  # sym -> trang thai partial/BE/trail
        self.last_exits: dict[str, dict] = {}  # sym -> {reason, r, won, pnl} cho journal/learner
        # (20/10) B-024: sym -> so lan LIEN TIEP khong dong duoc vi the bui (het nguong ⇒ bo quan ly)
        self.dust_fail: dict[str, int] = {}
        # (B-095) gia moi nhat moi vi the (do `_monitor`) de tinh PnL dang mo cua bot
        self._last_prices: dict[str, float] = {}
        # (28/12, B-119..B-121) "luon co SL/TP" — dung trong turbo_demo
        self._adopt_due = ""           # ly do phai doc lai vi the tren san truoc khi mo lenh ("" = khong)
        self._no_sl_until = 0.0        # san vua tu choi lenh cat lo -> tam ngung mo lenh moi toi moc nay
        self._stop_crossed = False     # san bao gia DA vuot moc SL/TP (-2021)
        self._exit_seen = False        # vi the trong so sach vua bien mat tren san

    def open_bot_pnl(self) -> float:
        """PnL dang mo cua bot (USDT) = phan da chot (partial) + chua thuc hien, moi vi the."""
        total = 0.0
        for sym, pos in list(self.portfolio.positions.items()):
            mt = self.managed.get(sym)
            entry = float(getattr(mt, "entry", 0.0) or getattr(pos, "entry", 0.0) or 0.0)
            qty = float(getattr(mt, "qty", 0.0) or getattr(pos, "qty", 0.0) or 0.0)
            direction = str(getattr(mt, "direction", "") or getattr(pos, "direction", "")).upper()
            px = float(self.__dict__.setdefault("_last_prices", {}).get(sym) or entry)
            unreal = qty * (px - entry) if direction == "LONG" else qty * (entry - px)
            total += float(getattr(mt, "booked_pnl", 0.0) or 0.0) + unreal
        return total

    def step(self, candles_provider=None) -> dict:
        if self.kill.tripped:
            return {"status": "KILLED", "reason": self.kill.reason}
        if self.kill.check(self.balance, bot_open_pnl=self.open_bot_pnl()):
            self._flatten("kill-switch")
            return {"status": "KILLED", "reason": self.kill.reason}
        exit_res = self._monitor(candles_provider)
        if isinstance(exit_res, dict) and "_error" in exit_res:
            return {"status": "KILLED", "reason": exit_res["_error"]}
        return self._scan_and_maybe_open(candles_provider)

    def _monitor(self, candles_provider=None):
        """Tra dict {symbol: 'TP'|'SL'|'SENT'|'BE'|'PARTIAL'} cho cac lenh vua dong.

        Quan ly lenh dong (muc 12/16/18): chot 50% tai +1R, doi SL ve hoa von,
        trailing theo ATR — giup tang win-rate ma khong doi chien luoc vao lenh.
        """
        closed: dict[str, str] = {}
        for sym, pos in list(self.portfolio.positions.items()):
            try:
                price = self._guard_price(sym, candles_provider)
                self.__dict__.setdefault("_last_prices", {})[sym] = float(price)
                mt = self._managed_for(sym, pos)
                # Vi the 'bui' ton dong (notional < MIN_NOTIONAL_USDT): san tu choi
                # dong lenh nua -> coi nhu DA DONG (ghi journal + bo state). Khong lam
                # thi 'xac' vi the nam mai trong portfolio (SKIP_OPEN vinh vien) va `n`
                # trong journal ket -> khong bao gio dat moc 50 lenh cho LIVE.
                if self._is_dust(mt.qty, price):
                    log.warning("DUST %s qty=%g notional=%.2f < %.2f -> chot so + ghi CLOSE",
                                sym, mt.qty, mt.qty * price, self.cfg.min_notional_usdt)
                    self._dust_close(sym, pos, mt, price)
                    if sym not in self.portfolio.positions:
                        closed[sym] = "DUST"
                    continue
                atr_est = abs(mt.entry - mt.initial_sl) / max(self.cfg.sl_atr_mult, 1e-9)
                mg = manage_trade(mt, price, atr_est,
                                  min_notional=self.cfg.min_notional_usdt)
                act = mg["action"]

                if act == "PARTIAL" and mg["close_qty"] > 0:
                    # (29/12, B-123) duoi 1 buoc thi san khong nhan lenh nao: chi doi SL, khong chot
                    q = (0.0 if mg["close_qty"] < 0.999999 * self._step(sym)
                         else self.exchange.quantize_qty(sym, mg["close_qty"]))
                    res_c = None
                    if q > 0:
                        res_c = self.exchange.close_position(sym, pos.direction, q)
                    if isinstance(res_c, dict) and res_c.get("already_closed"):
                        # (20/10) `-2022`: san bao vi the DA DONG (SL tren san khop TRUOC
                        # khi bot kip chot 50%) ⇒ KHONG phai loi: ghi nhan 1 lan dong THAT
                        # (SL) roi thoat. Truoc day nhanh nay roi vao `except` duoi ⇒
                        # `monitor ... failed` + `kill.register_error()` (**trip kill-switch
                        # oan** sau vai lan) + vi the con nam trong so sach them 1 vong.
                        log.warning("PARTIAL %s: san tra -2022 (vi the da dong truoc, "
                                    "qty con lai=%s) -> ghi CLOSE nhu SL",
                                    sym, res_c.get("left_qty"))
                        err = self._record_exit(sym, mt, price, "SL")
                        if err:
                            return err
                        if sym not in self.portfolio.positions:
                            closed[sym] = "SL"
                        continue
                    # (29/12, B-123) San cat `close_qty` xuong boi so cua buoc khoi luong, so lenh mong
                    # thi chi khop mot phan ⇒ so sach giam DUNG phan san da dong. Lech 1 buoc la SL/TP dat
                    # thieu 1 buoc: dong xong con 1 hop dong tran, khong lenh nao dong duoc (do that:
                    # ALT 27/12 so sach 14583.1 / san 14584; 20 cap trong `dust_skip.json`).
                    r_c = res_c if isinstance(res_c, dict) else {}
                    if r_c.get("before_qty") and r_c.get("left_qty") is not None:
                        q = max(0.0, round(float(r_c["before_qty"]) - float(r_c["left_qty"]), 10))
                    elif float(r_c.get("filled") or 0.0) > 0:
                        q = min(q, float(r_c["filled"]))
                    mt.booked_pnl *= q / float(mg["close_qty"])
                    pos.qty = mt.qty = round(float(pos.qty) - q, 10)
                    pos.sl = float(mg["new_sl"] or pos.sl)
                    # P0-5: qty da doi -> phai arm lai SL/TP theo qty CON LAI
                    # (stop cu van giu qty goc va co the dang ton 2-3 lenh chong nhau).
                    try:
                        _r = self.exchange.stop_tp_orders(sym, pos.direction, pos.qty,
                                                          pos.sl, pos.tp, cid_prefix="part")
                        record_protection(mt, _r)      # luu clientOrderId -> doi soat vong sau
                    except Exception as e:  # noqa: BLE001
                        log.warning("re-arm SL/TP sau PARTIAL %s that bai: %s", sym, e)
                    log.info("PARTIAL %s qty=%s SL->%s (%s)", sym, q, pos.sl, mg["reason"])
                    # Sau partial, qty con lai co the roi xuong duoi minNotional ->
                    # chot so luon (neu khong: 'xac' lenh + journal thieu CLOSE).
                    if self._is_dust(mt.qty, price):
                        log.warning("DUST sau PARTIAL %s qty=%g -> chot so + ghi CLOSE",
                                    sym, mt.qty)
                        self._dust_close(sym, pos, mt, price)
                        if sym not in self.portfolio.positions:
                            closed[sym] = "DUST"
                    continue

                if act in ("BE", "TRAIL") and mg["new_sl"]:
                    pos.sl = float(mg["new_sl"])
                    try:
                        _r = self.exchange.stop_tp_orders(sym, pos.direction, pos.qty,
                                                          pos.sl, pos.tp)
                        record_protection(mt, _r)      # SL doi -> id lenh doi -> luu lai
                    except Exception as e:  # noqa: BLE001
                        log.warning("re-arm SL %s failed: %s", sym, e)
                    log.info("%s %s SL->%s (%s)", act, sym, pos.sl, mg["reason"])
                    continue

                if act in ("EXIT_SL", "EXIT_TP"):
                    reason = "TP" if act == "EXIT_TP" else "SL"
                    err = self._record_exit(sym, mt, price, reason)
                    if err:
                        return err
                    if sym in self.portfolio.positions:
                        continue               # (B-118) chua dong duoc -> van giu, van canh
                    closed[sym] = ("TP" if self.last_exits.get(sym, {}).get("won")
                                   else reason)
                    continue

                s = self.sentiment.get(self.cfg.cryptopanic_token).score
                if (pos.direction == "LONG" and s <= -SENT_REVERSAL) or \
                   (pos.direction == "SHORT" and s >= SENT_REVERSAL):
                    # (B-094/095) PnL THAT cua lenh dong vi dao chieu sentiment (truoc day ghi
                    # cung 0.0 => lo that bien mat khoi kill-switch + journal).
                    res_s = trade_result(mt, "SENT", price)
                    if not self._close(sym, f"sentiment reversal {s}"):
                        continue               # (B-118) chua dong duoc -> van giu, van canh
                    self.last_exits[sym] = {"reason": "SENT", "r": res_s["r"],
                                            "won": res_s["won"], "pnl": res_s["pnl"],
                                            "direction": pos.direction, "ts": time.time()}
                    log_trade(event="CLOSE", pair=sym, direction=pos.direction,
                              timeframe=self.cfg.timeframe, entry=pos.entry,
                              qty=pos.qty, exit_price=price, r=res_s["r"],
                              won=res_s["won"], pnl=res_s["pnl"], reason="SENT",
                              r_valid=res_s.get("r_valid", True), fee=res_s.get("fee"))
                    closed[sym] = "SENT"
            except Exception as e:  # noqa: BLE001
                log.warning("monitor %s failed: %s", sym, e)
                if self.kill.register_error():
                    self._flatten("api errors")
                    return {"_error": "api errors"}
        return closed

    def _record_exit(self, sym: str, mt: ManagedTrade, price: float, reason: str, *,
                     ts: float | None = None) -> dict | None:
        """Ghi nhan MOT lan dong vi the THAT: last_exits + kill-switch + dong tren san
        + journal CLOSE (muc 17: R/won/pnl -> monitor_report tinh WR/PF).

        Tra `{"_error": ...}` neu kill-switch trip ngay tai lenh nay, nguoc lai None.

        (20/10) Tach ra de dung CHUNG cho MOI duong dong: EXIT_SL/EXIT_TP va truong hop
        `-2022` (san bao vi the da dong TRUOC khi bot kip chot 50%) — truoc day 2 duong
        nay ghi nhan khac nhau nen de lech journal.

        (23/12, B-092) `ts` = luc SAN khop that (lenh do san tu dong, xem
        `position_sync.settle_vanished`): ghi CLOSE dung gio khop de `reconcile` nhan ra va
        khong ghi bu lan 2.

        (28/12, B-118) San CHUA dong duoc -> khong ghi gi het (vi the van trong so sach), tra None.
        """
        res = trade_result(mt, reason, price)
        if not self._close(sym, f"{reason} @ {price} pnl={res['pnl']} R={res['r']}"):
            return None
        at_exchange = {"ts": float(ts), "exit_src": "exchange"} if ts else {}
        # Ghi lai ket qua (R thuc) cho journal + thong ke strategy + kill-switch
        self.last_exits[sym] = {"reason": reason, "r": res["r"],
                                "won": res["won"], "pnl": res["pnl"],
                                "partial": res.get("partial_done"),
                                "mfe_r": res.get("mfe_r"),
                                "direction": mt.direction,
                                "strategy": getattr(mt, "strategy", ""),
                                "kill_counted": True,
                                "ts": float(ts or time.time())}
        log_trade(event="CLOSE", pair=sym, direction=mt.direction,
                  timeframe=self.cfg.timeframe, entry=mt.entry,
                  qty=mt.init_qty, exit_price=price, r=res["r"],
                  won=bool(res["won"]), pnl=res["pnl"], reason=reason,
                  partial=res.get("partial_done"), mfe_r=res.get("mfe_r"),
                  strategy=getattr(mt, "strategy", ""),   # (19/11, B-060)
                  r_valid=res.get("r_valid", True), fee=res.get("fee"), **at_exchange)
        if self.kill.register_close(bool(res["won"]), getattr(self, "equity", 0.0) or self.balance,
                                    pnl=res.get("pnl")):
            self._flatten("kill-switch: thua lien tiep")
            return {"_error": self.kill.reason}
        return None

    def _managed_for(self, sym: str, pos: Position) -> ManagedTrade:
        """Lay (hoac tao) trang thai quan ly lenh cho 1 vi the dang mo.

        P0-fix (2026-10-01): ban cu so sanh `abs(mt.entry - pos.entry) > 1e-12` —
        chi can entry lech float nhon (hoac san lam tron khac chut) la TAO TRADE MOI,
        mat sach `initial_sl`/`partial_done`/`booked_pnl`. Hau qua that: partial chay
        lai lan 2 -> dong het vi the (XRP/SOL/AVAX dong oan 19:53) va journal thieu
        dong CLOSE (`n` ket o 46/50 -> khong bao gio qua duoc cong LIVE).
        Moc 1R + trang thai chot loi CHI co trong state => phai uu tien state.
        """
        mt = self.managed.get(sym)
        if mt is None or str(mt.direction).upper() != str(pos.direction).upper():
            mt = new_trade(sym, pos.direction, pos.entry, pos.qty, pos.sl, pos.tp)
            self.managed[sym] = mt
        return mt

    def _is_dust(self, qty: float, price: float) -> bool:
        """True neu notional qua nho de san cho phep dat/dong lenh."""
        try:
            return 0.0 < float(qty) * float(price) < float(self.cfg.min_notional_usdt)
        except (TypeError, ValueError):
            return False

    def _dust_close(self, sym: str, pos, mt: ManagedTrade, price: float) -> None:
        """Chot mot vi the 'bui' (qty con lai < minNotional) nhu mot lan CLOSE that.

        Vi sao: sau partial/BE, qty con lai co the nho den muc san TU CHOI dong lenh
        -> 'xac' vi the 0.01 lot nam mai trong portfolio (SKIP_OPEN vinh vien) va
        journal KHONG bao gio co dong CLOSE cho lenh do (WR/PF sai + `n` ket).

        ⚠️ (13/10) Su that tren LIVE: o HEDGE mode, lenh dong KHONG duoc dung
        `reduceOnly` ⇒ Binance tu choi `-4164 Order's notional must be no smaller
        than 5` cho vi the bui ⇒ vi the VAN NAM TREN SAN trong khi bot da xoa khoi
        so sach = **vi the mo coi, khong SL/TP, khong ai quan ly** (do duoc 13/10:
        LIVE co 3 vi the nhu vay: 1000PEPE/HYPE/ONDO). Vi the: sau khi dong, DOC LAI
        vi the THAT; neu san van giu thi GIU LAI trong so sach + arm bao ve + canh bao,
        khong duoc bo roi.

        (28/12, B-118) `_close` nay GIU so sach + SL/TP khi chua dong duoc, nen o day chi con dem so
        lan bi tu choi. CLOSE ghi khi da dong THAT hoac khi chiu thua: truoc day ghi TRUOC khi hoi san
        ⇒ moi lan bi tu choi la them 1 dong CLOSE gia.
        """
        if not self._close(sym, f"DUST qty={mt.qty:g} < minNotional @ {price}"):
            try:
                # (20/10) Doc DUNG PHIA: HEDGE co 2 dong LONG/SHORT cho CUNG symbol —
                # doc nham phia ⇒ tuong "da dong" trong khi vi the VAN nam tren san.
                left = (self.exchange.position_qty(sym, direction=pos.direction)
                        if hasattr(self.exchange, "position_qty") else None)
            except Exception:  # noqa: BLE001
                left = None
            if not left:
                return                 # khong doc duoc, hoac vua dong xong -> vong sau ghi theo fill that
            n = int(self.dust_fail.get(sym, 0)) + 1
            self.dust_fail[sym] = n
            if n < DUST_MAX_FAILS:
                log.error("DUST %s qty=%g: san TU CHOI dong (notional qua nho) lan %d/%d -> GIU LAI "
                          "vi the va SL/TP tren san; se BO QUAN LY neu con that bai.",
                          sym, abs(float(left)), n, DUST_MAX_FAILS)
                return
            self._dust_give_up(sym, abs(float(left)), n)
        self.dust_fail.pop(sym, None)
        res = trade_result(mt, "PARTIAL", price)
        self.last_exits[sym] = {"reason": "DUST", "r": res["r"], "won": res["won"],
                                "pnl": res["pnl"], "partial": res.get("partial_done"),
                                "mfe_r": res.get("mfe_r"), "direction": mt.direction,
                                "ts": time.time()}
        log_trade(event="CLOSE", pair=sym, direction=mt.direction,
                  timeframe=self.cfg.timeframe, entry=mt.entry, qty=mt.init_qty,
                  exit_price=price, r=res["r"], won=bool(res["won"]), pnl=res["pnl"],
                  reason="DUST", partial=res.get("partial_done"),
                  mfe_r=res.get("mfe_r"),
                  strategy=getattr(mt, "strategy", ""),     # (19/11, B-060)
                  r_valid=res.get("r_valid", True), fee=res.get("fee"))

    def _dust_give_up(self, sym: str, left: float, tries: int) -> None:
        """B-024: vi the bui KHONG THE dong ⇒ BO QUAN LY (1 lan bao, khong lap mai).

        Do that 20/10 (TESTNET, BANK): vi the **1 hop dong** = 0.026 USDT trong khi san yeu
        cau toi thieu **5 USDT** ⇒ khong lenh MARKET/LIMIT nao dong duoc. Bot cu giu lai nen
        moi ~4 phut lai "dong that bai" ⇒ ghi 1 dong CLOSE GIA vao journal (lam sai WR/PF)
        + arm lai SL/TP (ton han ngach stop-order) — **log ON ma vo dung, mai mai**.

        Nay: ghi symbol vao `logs/dust_skip.json`, bo khoi so sach, bao 1 lan. Vong `adopt`
        sau bo qua symbol do (khong keo lai) — vi the van nam tren san voi gia tri ~0 va
        KHONG con lam rac journal/re-arm. Muon theo doi lai: xoa symbol khoi file do.
        """
        self.portfolio.positions.pop(sym, None)
        self.managed.pop(sym, None)
        self.dust_fail.pop(sym, None)
        why = ("vi the bui khong the dong: qty=%g, notional < minNotional cua san; "
               "that bai %d lan" % (left, tries))
        res = add_dust_skip(sym, why=why)
        log.warning("DUST %s qty=%g: KHONG THE DONG (%d lan that bai) -> BO QUAN LY "
                    "(ghi vao %s). Vi the van nam tren san (gia tri ~0); tu day khong con "
                    "lam rac journal/re-arm moi vong. Bo bang: xoa symbol khoi file do.",
                    sym, left, tries, res.get("path") or "(ghi file LOI)")

    def _scan_and_maybe_open(self, candles_provider=None) -> dict:
        cfg = self.cfg
        senti = self.sentiment.get(cfg.cryptopanic_token)
        cands: list[Candidate] = []
        for sym in cfg.symbols:
            try:
                if candles_provider:
                    df = candles_provider(sym)
                else:
                    df = self.exchange.fetch_ohlcv(sym, cfg.timeframe, cfg.ohlcv_limit)
                t = technical_score(df, cfg.atr_period)
                if self.kill.check(self.balance, t["atr_pct"],
                                   bot_open_pnl=self.open_bot_pnl()):
                    self._flatten("volatility kill-switch")
                    return {"status": "KILLED", "reason": self.kill.reason}
                cands.append(Candidate(sym, t["score"], senti.score, t["atr"], t["close"]))
            except Exception as e:  # noqa: BLE001
                log.warning("scan %s failed: %s", sym, e)
                if self.kill.register_error():
                    self._flatten("api errors")
                    return {"status": "KILLED", "reason": self.kill.reason}
        self.kill.reset_errors()
        if not cands:
            return {"status": "WAIT", "reason": "no data"}
        decision = rank_markets(cands, cfg.w_tech, cfg.w_sent,
                                cfg.min_alpha_score, cfg.min_edge)
        if decision["action"] == "WAIT":
            out = {"status": "WAIT"}
            out.update({k: v for k, v in decision.items() if k != "ranked"})
            return out
        direction, symbol = decision["action"], decision["symbol"]
        best: Candidate = decision["candidate"]
        veto = sentiment_veto(direction, senti.score, cfg.block_long_below, cfg.block_short_above)
        if veto:
            return {"status": "BLOCKED", "reason": veto, "symbol": symbol}
        ok, reason = self.portfolio.can_open(symbol, direction)
        if not ok:
            return {"status": "BLOCKED", "reason": reason, "symbol": symbol}
        # Dong bo balance that tu san (neu doc duoc) truoc khi size lenh.
        # Neu san = 0 ma cfg.balance > 0 -> bao loi ro rang thay vi -2019 kho hieu.
        live_bal = self.exchange.fetch_balance_usdt() if not cfg.dry_run else None
        if live_bal is not None:
            self.balance = live_bal
            self.equity = live_bal
            if live_bal <= 0:
                return {"status": "BLOCKED", "symbol": symbol, "direction": direction,
                        "reason": "vi demo futures = 0 USDT (nap faucet demo.binance.com -> Wallet/Faucet). "
                                  "Bot size theo BALANCE_USDT nhung san can margin that de khop."}
        lv = atr_levels(best.close, best.atr, direction, cfg.sl_atr_mult, cfg.tp_atr_mult)
        assert lv["rr"] >= 2.0 - 1e-9, "R:R violated"
        qty = position_size(self.balance, cfg.risk_per_trade_pct, lv["entry"], lv["sl"])
        qty = self.exchange.quantize_qty(symbol, qty)
        if qty <= 0:
            return {"status": "BLOCKED", "symbol": symbol,
                    "reason": "qty sau khi chuan hoa < min amount cua san (tang BALANCE/RISK hoac doi cap thanh khoan cao)"}
        # Margin uoc tinh = notional / leverage; chan truoc neu vuot balance.
        need_margin = (qty * lv["entry"]) / max(cfg.leverage, 1)
        if not cfg.dry_run and live_bal is not None and need_margin > live_bal:
            return {"status": "BLOCKED", "symbol": symbol, "direction": direction,
                    "qty": qty, "need_margin": round(need_margin, 2),
                    "reason": f"margin uoc tinh {need_margin:.2f} USDT > so du {live_bal:.2f} "
                              f"(giam LEVERAGE/RISK hoac nap them faucet)"}
        self.exchange.set_leverage(symbol, cfg.leverage)
        _r = None                              # response arm SL/TP (de luu clientOrderId)
        try:
            entry_res = self.exchange.market_entry(symbol, direction, qty)
            # (27/11, B-075) Gia vao THAT (khop trung binh) la goc cua R/BE/partial, khong
            # phai gia KE HOACH. San khong tra `average` ⇒ hoi lai lenh do (B-106), roi moi giu plan.
            _fill = entry_fill(self.exchange, symbol, entry_res)
            if _fill > 0:
                lv = dict(lv)
                lv["entry"] = float(_fill)
            _r = self.exchange.stop_tp_orders(symbol, direction, qty, lv["sl"], lv["tp"])
        except Exception as e:  # noqa: BLE001  (vd: -2019 margin, -4003 qty...)
            log.warning("order %s %s failed: %s", direction, symbol, e)
            # P0-4: loi mang co the xay ra SAU khi san da khop -> kiem tra vi the that
            # truoc khi ket luan that bai (neu khong vong sau se mo trung = gap doi risk).
            landed = self.exchange.position_qty(symbol)
            if landed:
                _pos = Position(symbol, direction, lv["entry"], landed, lv["sl"], lv["tp"])
                _r2 = self.exchange.stop_tp_orders(symbol, direction, landed,
                                                   lv["sl"], lv["tp"])
                self.portfolio.open(_pos)
                record_protection(self._managed_for(symbol, _pos), _r2)
                log.warning("entry %s bao loi nhung vi the DA mo qty=%s -> ghi nhan",
                            symbol, landed)
                out = {"status": "OPENED", "symbol": symbol, "direction": direction,
                       "qty": landed, "recovered": True, "reason": str(e)[:200]}
                out.update(lv)
                return out
            return {"status": "ORDER_FAILED", "symbol": symbol, "direction": direction,
                    "qty": qty, "reason": str(e)[:300]}
        self.portfolio.open(Position(symbol, direction, lv["entry"], qty, lv["sl"], lv["tp"]))
        # (02/10) managed tao NGAY khi mo (truoc day tao o vong monitor dau tien) de
        # initial_sl/init_qty dung tu dau va ghi duoc id lenh bao ve vao state.
        record_protection(self._managed_for(symbol, self.portfolio.positions[symbol]), _r)
        log.info("OPEN %s %s qty=%s SL=%s TP=%s alpha=%s", direction, symbol,
                 qty, lv["sl"], lv["tp"], best.alpha)
        out = {"status": "OPENED", "symbol": symbol, "direction": direction, "qty": qty}
        out.update(lv)
        out.update({"alpha": best.alpha, "entry_res": entry_res})
        return out

    def _price(self, symbol: str, candles_provider=None) -> float:
        if candles_provider:
            return float(candles_provider(symbol)["close"].iloc[-1])
        return self.exchange.last_price(symbol)

    def _guard_price(self, symbol: str, candles_provider=None) -> float:
        """(B-114) Gia de xet SL/TP/chot mot phan: CUNG loai voi lenh SL/TP dang treo tren san.

        Neu khong, lenh tren san chay theo gia mark ma bot van dong oan khi vong quet roi dung luc
        gia khop giat ao. Khong doc duoc gia mark -> dung gia khop nhu cu, KHONG bo canh.
        """
        if not candles_provider and getattr(self.exchange, "protect_trigger", "last") == "mark":
            try:
                return self.exchange.mark_price(symbol)
            except Exception as e:  # noqa: BLE001
                log.warning("khong doc duoc gia mark %s (%s) -> tam xet SL/TP theo gia khop",
                            symbol, str(e)[:120])
        return self._price(symbol, candles_provider)

    def _close(self, symbol: str, reason: str) -> bool:
        """Dong vi the tren san. True = phan cua bot da dong xong.

        (28/12, B-118) CHUA dong duoc ⇒ GIU so sach va GIU SL/TP tren san, vong sau thu lai.
        Truoc day xoa ca hai truoc khi biet ket qua. Do that LIVE 20/11 10:28 (san chan IP):
        4 vi the tien that khong con SL va khong ai quan ly toi 12:12.
        """
        pos = self.portfolio.positions.get(symbol)
        left = 0.0 if pos is None else self._send_close(symbol, pos)
        if left is None or left > 0:
            log.error("CHUA DONG DUOC %s (%s): san con %s -> giu trong so sach + giu SL/TP, "
                      "vong sau thu lai", symbol, reason,
                      "bao nhieu khong doc duoc" if left is None else "%g" % left)
            return False
        self.portfolio.close(symbol)
        self.__dict__.setdefault("_last_prices", {}).pop(symbol, None)
        self.managed.pop(symbol, None)  # ket thuc chu ky quan ly partial/BE/trail
        if left == DUST_LEFT:
            add_dust_skip(symbol, why="phan du sau khi san dong gan het, notional < minNotional cua san")
            log.warning("CLOSE %s %s: con phan du qua nho, san khong cho dong -> de yen lenh SL/TP "
                        "dang treo tren san cho no", symbol, reason)
        elif pos is not None:
            # P0-5: don sach lenh treo con lai — neu khong, STOP/TP cu se kich hoat
            # va dong nham vi the MOI mo sau do tren cung cap.
            try:
                self.exchange.cancel_symbol_orders(symbol)
            except Exception as e:  # noqa: BLE001
                log.warning("cancel orders %s failed: %s", symbol, e)
            log.info("CLOSE %s %s", symbol, reason)
        return True

    def _send_close(self, symbol: str, pos: Position) -> float | None:
        """Gui lenh dong roi HOI LAI san. Tra khoi luong CUA BOT con mo.

        0.0 = xong · None = khong ro · DUST_LEFT = chi con phan du ma san khong cho dong (`-4164`).
        """
        ex, r = self.exchange, {}
        tries = 3                          # san can mot nhip de cap nhat vi the sau khi khop
        try:
            r = ex.close_position(symbol, pos.direction, pos.qty)
            r = r if isinstance(r, dict) else {}
        except Exception as e:  # noqa: BLE001
            log.warning("close %s failed: %s", symbol, e)
            if order_rejected(e):
                # Lenh chac chan KHONG vao. Vi the co the da het tu truoc (SL vua khop, san go niem yet
                # va tat toan) ⇒ hoi 1 lan; dang bi chan IP (-1003) thi khong goi them.
                left = None if "-1003" in str(e) else ex.position_qty(symbol, direction=pos.direction)
                if left is not None and left <= 0:
                    return 0.0
                if "-4164" in str(e) and left is not None and left < 0.5 * pos.qty:
                    return DUST_LEFT       # SL khop gan het, phan du qua nho de san cho dong
                return float(pos.qty)      # con nguyen: SL/TP dang treo tren san van giu no
            tries = 1                      # loi mang: lenh co the DA vao -> hoi lai 1 lan
        if r.get("already_closed"):
            # (20/10) `-2022`: SL/TP dat TREN SAN da khop truoc khi bot kip gui
            # lenh dong ⇒ vi the ve 0. Khong con WARNING + khong doi vong sau
            # `reconcile` don nua (xem `exchange.close_position`).
            log.info("CLOSE %s: san bao vi the DA DONG truoc (-2022, qty con lai=%s)"
                     " -> coi nhu da dong", symbol, r.get("left_qty"))
        elif r.get("closed_without_reduce_only"):
            # San tu choi `reduceOnly` ⇒ dong bang qty THAT lay tu san (20/10).
            log.info("CLOSE %s: san tu choi `reduceOnly` (-2022) -> da gui lenh dong bang "
                     "qty THAT cua san (%s)", symbol, r.get("qty"))
        if r.get("flipped"):
            # SL khop DUNG LUC gui lenh ⇒ lenh cua bot mo nguoc chieu. `adopt` khong nhan vi the
            # la nen phai dong lai NGAY, dung 1 lan, khong qua khoi luong bot vua gui.
            log.error("CLOSE %s: VI THE LAT CHIEU sau khi dong (con %s %s tren san) -> dong lai ngay",
                      symbol, r.get("flipped_qty"), r.get("flipped"))
            try:
                ex.close_position(symbol, r["flipped"],
                                  min(float(r.get("flipped_qty") or 0.0), float(pos.qty)))
            except Exception as e:  # noqa: BLE001
                log.error("CLOSE %s: KHONG dong duoc vi the lat chieu, kiem tra tay: %s", symbol, e)
            return 0.0
        if (r.get("dry_run") or r.get("already_closed") or r.get("left_qty") == 0
                or not hasattr(ex, "position_qty")):
            return 0.0
        left = None
        for i in range(tries):
            if i:
                time.sleep(0.4)
            try:
                left = ex.position_qty(symbol, direction=pos.direction)
            except Exception:  # noqa: BLE001
                left = None
            if left is not None and float(left) <= 0:
                return 0.0
        if left is None:
            return None
        # San con giu. Bot da dong du phan MINH thi phan con lai la cua nguon khac cung cap.
        before = r.get("before_qty")
        done = float(before) - float(left) if before is not None else float(r.get("filled") or 0.0)
        mine = round(float(pos.qty) - max(done, 0.0), 10)
        if mine <= 0.999999 * self._step(symbol):      # khong con du 1 buoc khoi luong
            log.warning("CLOSE %s: phan cua bot da dong, san con %s hop dong cua nguon khac -> de yen",
                        symbol, left)
            return 0.0
        pos.qty = mine                     # khop mot phan: vong sau chi dong phan con lai
        return pos.qty

    def _step(self, symbol: str) -> float:
        """Buoc khoi luong cua san; 0.0 = khong biet."""
        return float(self.exchange.qty_step(symbol)) if hasattr(self.exchange, "qty_step") else 0.0

    def _flatten(self, reason: str) -> None:
        """Dong HET vi the dang mo + GHI CLOSE vao journal.

        (02/10) Truoc day `_flatten` chi goi `_close` (khong ghi CLOSE) -> journal co OPEN
        "mo coi". Thuc te 01/10: 5 lenh (XRP/SOL/ADA/DOGE/SOL mo luc 17:00-17:33) bi
        kill-switch flatten luc 18:00 ma KHONG co dong CLOSE nao -> n/WR/PF va gate LIVE
        doc sai; va khi lenh thu 5 lam trip thi chinh no cung khong duoc ghi (vi
        `register_close` return True truoc khi kip ghi). Nay ghi du cho ca 2 truong hop.
        """
        for sym in list(self.portfolio.positions):
            pos = self.portfolio.positions.get(sym)
            mt = self.managed.get(sym)
            try:
                price = float(self._price(sym))
            except Exception:  # noqa: BLE001  (khong doc duoc gia -> dung gia vao)
                price = float(getattr(pos, "entry", 0.0) or 0.0)
            if not self._close(sym, reason) or pos is None:   # dong that tren san + don lenh treo
                continue                      # (B-118) chua dong duoc: giu so sach + SL/TP, KHONG ghi CLOSE
            res = (trade_result(mt, "FLATTEN", price) if mt is not None else
                   {"r": 0.0, "won": False, "pnl": 0.0, "mfe_r": 0.0, "partial_done": False})
            direction = mt.direction if mt is not None else pos.direction
            self.last_exits[sym] = {"reason": "FLATTEN", "r": res["r"], "won": res["won"],
                                    "pnl": res["pnl"], "direction": direction,
                                    "partial": res.get("partial_done"),
                                    "mfe_r": res.get("mfe_r"), "ts": time.time()}
            log_trade(event="CLOSE", pair=sym, direction=direction,
                      timeframe=self.cfg.timeframe,
                      entry=(mt.entry if mt is not None else pos.entry),
                      qty=(mt.init_qty if mt is not None else pos.qty),
                      exit_price=price, r=res["r"], won=bool(res["won"]), pnl=res["pnl"],
                      reason="FLATTEN", partial=res.get("partial_done"),
                      mfe_r=res.get("mfe_r"),
                      strategy=(getattr(mt, "strategy", "") if mt is not None else ""),
                      r_valid=res.get("r_valid", True), fee=res.get("fee"))
            log.info("FLATTEN ghi CLOSE %s r=%s pnl=%s (%s)", sym, res["r"], res["pnl"], reason)

    def run_forever(self) -> None:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
        log.info("Bot start dry_run=%s symbols=%s", self.cfg.dry_run, self.cfg.symbols)
        while not self.kill.tripped:
            try:
                log.info("step -> %s", self.step())
            except Exception as e:  # noqa: BLE001
                log.exception("loop error: %s", e)
                if self.kill.register_error():
                    self._flatten("fatal errors")
                    break
            time.sleep(self.cfg.poll_interval_sec)
        log.warning("STOPPED: %s", self.kill.reason)
