"""Non-overlapping position manager: never duplicate a symbol, max 1 best setup
(or optional opposite-direction hedge on different symbols)."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Position:
    symbol: str
    direction: str  # LONG | SHORT
    entry: float
    qty: float
    sl: float
    tp: float


def planned_risk_usd(entry: float, sl: float, qty: float) -> float:
    """Risk du kien (USDT) neu gia cham SL: |entry - SL| x qty."""
    if entry <= 0 or qty <= 0:
        return 0.0
    return abs(float(entry) - float(sl)) * abs(float(qty))


def total_risk_pct(positions: dict, equity: float,
                   initial_sl: dict | None = None) -> float:
    """Tong risk dang mo (% equity) theo SL BAN DAU (1R) — dung moc 1R de khong
    bi danh lua khi SL da doi ve hoa von (BE lam risk hien tai = 0 nhung risk that
    cua lenh van la khoang entry -> SL ban dau)."""
    if equity <= 0 or not positions:
        return 0.0
    sl0 = initial_sl or {}
    tot = 0.0
    for sym, p in positions.items():
        sl = float(sl0.get(sym) or getattr(p, "sl", 0.0) or 0.0)
        tot += planned_risk_usd(p.entry, sl, p.qty)
    return 100.0 * tot / float(equity)


def can_add_risk(positions: dict, equity: float, cap_pct: float,
                 new_risk_usd: float, initial_sl: dict | None = None) -> tuple:
    """Co duoc mo them 1 lenh risk `new_risk_usd` khong? Tra (ok, ly do).

    P0-6: chan truoc khi tong risk vuot tran (vi du 4 vi the x 1% > 2% lo ngay).
    """
    cur = total_risk_pct(positions, equity, initial_sl)
    add = 100.0 * max(new_risk_usd, 0.0) / max(float(equity), 1e-9)
    if cur + add > cap_pct + 1e-9:
        return False, (f"tran risk danh muc: dang {cur:.2f}% + moi {add:.2f}% > "
                       f"{cap_pct:.2f}% (MAX_TOTAL_RISK_PCT)")
    return True, "ok"


def fit_to_cap(positions: dict, equity: float, cap_pct: float, new_risk_usd: float,
               initial_sl: dict | None = None, max_cut: float = 0.10) -> float:
    """He so co khoi luong lenh moi cho VUA tran tong risk: 1.0 = du cho, 0.0 = khong du cho.

    (24/12, B-106) 4 lenh x 0,4% = dung bang tran 1,6%, nen chi can cac lenh dang giu khop xau hon
    ke hoach vai phan nghin la lenh thu tu khong bao gio vao duoc. Chi co toi da `max_cut`; tong
    risk KHONG BAO GIO vuot tran (nguoi goi van phai hoi `can_add_risk` sau khi co).
    """
    if new_risk_usd <= 0 or equity <= 0:
        return 1.0
    room = cap_pct - total_risk_pct(positions, equity, initial_sl)
    k = room * float(equity) / (100.0 * float(new_risk_usd))
    return 1.0 if k >= 1.0 else (k if k >= 1.0 - max_cut else 0.0)


def risk_cap_base(balance: float, equity: float) -> float:
    """Mau so PHAI dung cho `can_add_risk` — CUNG GOC voi `size_base` = min(BALANCE_USDT, equity).

    LOP LOI THAT (09/11, B-049): risk/lanh duoc tinh tren `size_base`
    (= `min(BALANCE_USDT, equity)`, TESTNET = 1000) nhung TRAN TONG risk lai tinh tren
    `equity` THAT cua san (demo testnet ~3000). Moi lenh 4 USDT vi vay chi chiem **0,13%**
    thay vi **0,4%** ⇒ tran 1,6% cho phep ~12 vi the thay vi 4. Do that tren TESTNET:
    **13 vi the mo trong 45 giay** (09:27:41 → 09:28:07) va **20 vi the** con mo, dot het
    ngan sach rui ro ⇒ moi entry sau do bi `SKIP_RISK` ("dang 1,59% + moi 0,13% > 1,60%").

    Nguyen tac: tu so va mau so phai cung mot goc von. Neu khong, "tran %" chi la con so
    trang tri — dung lop loi "cau hinh co chu nhung khong co tac dung".
    """
    b, e = float(balance or 0.0), float(equity or 0.0)
    if b > 0 and e > 0:
        return min(b, e)
    return b or e or 1.0


@dataclass
class PortfolioManager:
    max_positions: int = 1
    allow_hedge_opposite: bool = False
    positions: dict = field(default_factory=dict)  # symbol -> Position

    def can_open(self, symbol: str, direction: str) -> tuple[bool, str]:
        if symbol in self.positions:
            return False, f"duplicate blocked: {symbol} already open"
        # (06/11, B-043) "Single Best Setup" CHI dung khi CHI CO 1 slot.
        # LOP LOI THAT (do 06/11): dieu kien cu `if self.positions and not
        # allow_hedge_opposite` chan MOI cap khac khi da co 1 vi the — du
        # `MAX_POSITIONS=4`. Hau qua: bot "treo 1 lenh" va chi vao lenh moi khi
        # vi the hien tai cham TP/SL (do that: SKIP_MAX_POS x2777 tren LIVE,
        # SKIP_RISK x1669+ tren TESTNET; nguoi van hanh bao dung hien tuong nay).
        # Nay: nhieu slot ⇒ cho phep nhieu cap KHAC SYMBOL cung luc; tran tong
        # risk van do `can_add_risk(MAX_TOTAL_RISK_PCT)` giu o tang tren.
        if self.max_positions <= 1 and self.positions:
            open_sym = next(iter(self.positions))
            return False, (f"single-best-setup: {open_sym} already open "
                           f"(MAX_POSITIONS={self.max_positions})")
        if len(self.positions) >= self.max_positions:
            return False, f"max positions {self.max_positions} reached"
        if self.allow_hedge_opposite:
            for p in self.positions.values():
                if p.direction == direction:
                    return False, f"same-direction risk blocked ({direction})"
        return True, "ok"

    def open(self, pos: Position) -> None:
        ok, reason = self.can_open(pos.symbol, pos.direction)
        if not ok:
            raise RuntimeError(reason)
        self.positions[pos.symbol] = pos

    def close(self, symbol: str) -> Position | None:
        return self.positions.pop(symbol, None)

    def check_exit(self, symbol: str, price: float) -> str | None:
        """Return 'SL' | 'TP' | None based on current price."""
        p = self.positions.get(symbol)
        if not p:
            return None
        if p.direction == "LONG":
            if price <= p.sl:
                return "SL"
            if price >= p.tp:
                return "TP"
        else:
            if price >= p.sl:
                return "SL"
            if price <= p.tp:
                return "TP"
        return None
