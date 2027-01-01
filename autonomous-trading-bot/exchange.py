"""ccxt Binance USDT-M Futures wrapper (testnet aware, DRY_RUN safe).

- Du lieu public (OHLCV/ticker) luon doc duoc KHONG can API key.
- Chi khi dat lenh that (DRY_RUN=false) moi can key/secret.
"""
from __future__ import annotations

import os
import re
import secrets
import time

import pandas as pd

import entry_model


def request_ip_from_error(msg: str) -> str:
    """IP mà Binance THẤY khi trả lỗi -2015 (rỗng nếu Binance không nêu).

    Vì sao cần: máy có nhiều đường ra Internet (2 WAN/CGNAT) ⇒ IP mà Binance thấy
    có thể KHÁC IP `api.ipify.org` báo. Khi đó bật 'Restrict access to trusted IPs'
    là bẫy: key "đúng" vẫn lỗi -2015 ngẫu nhiên, bot LIVE có thể không đặt được SL.
    """
    m = re.search(r"request ip:\s*([0-9]{1,3}(?:\.[0-9]{1,3}){3})", str(msg or ""))
    return m.group(1) if m else ""


def _cid(tag: str) -> str:
    """clientOrderId <= 36 ky tu (gioi han Binance), duy nhat cho tung lenh.

    P0-4: co idempotency -> timeout mang KHONG lam bot mo trung vi the.
    """
    t = "".join(ch for ch in str(tag) if ch.isalnum())[:8] or "x"
    return ("glow" + t + str(int(time.time() * 1000)) + secrets.token_hex(3))[:36]


def own_order(o) -> bool:
    """Lenh do BOT dat? (01/01/2027, B-126) Lenh cua nguon khac, ke ca lenh dat tay, thi khong dung den."""
    return str((o or {}).get("clientOrderId") or "").startswith("glow")


def is_reduce_only_rejected(err) -> bool:
    """Loi `-2022 ReduceOnly Order is rejected` (= vi the da dong TRUOC do)?

    Vi sao can (19/10, tai dien 20/10): khi SL/TP dat TREN SAN khop truoc, vi the ve 0
    ngay tai thoi diem bot gui lenh dong ⇒ san tu choi lenh giam vi the bang `-2022`.
    Day KHONG phai loi he thong ma la "dua nhau ve dich": phai xu ly tuong minh.
    """
    return classify_error(err)["code"] == "REDUCE_ONLY"


#: (28/12, B-120) Ma loi Binance nghia la "KHONG RO lenh da vao hay chua" (khac voi bi tu choi).
_UNSURE_CODES = (-1000, -1001, -1006, -1007)


def order_rejected(err) -> bool:
    """San noi RO la khong nhan lenh? False = loi mang / het gio: lenh co the DA vao."""
    m = re.search(r'"code"\s*:\s*(-\d+)', str(err))
    if m:
        return int(m.group(1)) not in _UNSURE_CODES
    return any(c.__name__ == "ExchangeError" for c in type(err).__mro__)      # ccxt tu choi truoc khi gui


#: (15/11, B-056) MOT bang phan loai cho moi loi san. Truoc day moi noi tu do regex mot kieu:
#: `is_reduce_only_rejected` tim "-2022", `parse_ban_until` tim "banned until", turbo_demo bat
#: "-1003" bang chuoi con ⇒ cung 1 loi duoc hieu khac nhau o 3 cho. Bang nay la nguon duy nhat.
#: Thu tu QUAN TRONG: cu the truoc, tong quat sau (vd `-2019 Margin is insufficient` phai la
#: INSUFFICIENT_MARGIN, khong duoc roi vao ORDER_REJECT).
_ERROR_RULES: tuple = (
    # (ma, dau hieu) — dau hieu khop case-insensitive trong chuoi loi
    ("API_BAN", ("-1003", "way too many", "teapot", "banned until")),
    ("RATE_LIMIT", ("-1015", "too many orders", "rate limit")),
    ("TIMESTAMP", ("-1021", "timestamp for this request")),
    ("AUTH", ("-2015", "invalid api-key", "api-key format", "signature for this request")),
    ("REDUCE_ONLY", ("-2022", "reduceonly order is rejected")),
    ("INSUFFICIENT_MARGIN", ("-2019", "margin is insufficient")),
    ("MIN_NOTIONAL", ("-4164", "-4014", "notional")),
    ("PROTECTION_LIMIT", ("-4045", "-4130", "stop order")),
    ("LEVERAGE", ("-4048", "-4028", "leverage")),
    ("POSITION_SIDE", ("-4061", "position side")),
    ("PRICE_FILTER", ("-4131", "price filter", "percent price")),
    ("QTY_RULE", ("-4003", "-1111", "quantity")),
    ("NETWORK", ("timeout", "timed out", "connection", "temporarily unavailable",
                 "network", "ssl", "proxy")),
)


def classify_error(err) -> dict:
    """Phan loai 1 loi san -> dict (ma, ma Binance, retryable, moc het bi chan, tho).

    Tra: {"code", "binance", "retryable", "ban_until", "text"}
      - `code`    : ma trong `reason_codes` (API_BAN/AUTH/...) hoac ORDER_REJECT
      - `binance` : so loi Binance neu doc duoc (-1003, -2019, ...), nguoc lai 0
      - `retryable`: loi TAM THOI (mang, rate limit, timestamp) ⇒ thu lai duoc
      - `ban_until`: epoch GIAY neu bi chan IP (0 = khong bi chan)
    """
    s = str(err or "")
    low = s.lower()
    code = "ORDER_REJECT"
    for name, hints in _ERROR_RULES:
        if any(h in low for h in hints):
            code = name
            break
    m = re.search(r"-(\d{4})", s)
    num = -int(m.group(1)) if m else 0
    ban = 0.0
    if code == "API_BAN":
        mb = re.search(r"banned until (\d{10,13})", s)
        if mb:
            try:
                v = float(mb.group(1))
            except ValueError:
                v = 0.0
            ban = v / 1000.0 if v > 1e11 else v
        if ban <= 0:
            ban = time.time() + 900.0        # 418 khong kem moc -> nghi 15 phut (nhu truoc)
    return {"code": code, "binance": num,
            "retryable": code in ("NETWORK", "RATE_LIMIT", "TIMESTAMP"),
            "ban_until": ban, "text": s[:200]}



def _row_side(p) -> str | None:
    """`LONG`/`SHORT` cua 1 dong vi the ccxt (None = khong doc duoc phia)."""
    d = p or {}
    s = str(d.get("side") or "").upper()
    if s not in ("LONG", "SHORT"):
        s = str((d.get("info") or {}).get("positionSide") or "").upper()
    return s if s in ("LONG", "SHORT") else None


def _row_qty(p) -> float | None:
    """So hop dong cua 1 dong vi the (None = du lieu hong)."""
    try:
        return abs(float((p or {}).get("contracts") or 0))
    except (TypeError, ValueError):
        return None


def to_ccxt_symbol(raw: str) -> str:
    """`AEROUSDT` -> `AERO/USDT:USDT` (giu nguyen neu da dung dang ccxt)."""
    s = str(raw or "")
    if "/" in s:
        return s
    if s.endswith("USDT") and len(s) > 4:
        return "%s/USDT:USDT" % s[:-4]
    return s


def to_raw_symbol(sym: str) -> str:
    """`AERO/USDT:USDT` -> `AEROUSDT` (endpoint algo nhan symbol tran)."""
    return str(sym or "").replace("/", "").split(":")[0]


#: (27/12, B-114) SL/TP chay theo gia nao: `mark` = gia mark cua san, `last` = gia khop cuoi.
WORKING_TYPES = {"mark": "MARK_PRICE", "last": "CONTRACT_PRICE"}


def protect_price_type(trigger: str | None, testnet: bool) -> str:
    """`PROTECT_TRIGGER` -> 'mark' | 'last'. `auto`/rong: DEMO = mark, LIVE = last (nhu cu).

    Vi sao DEMO dung mark (do 22-27/12, 150 cap): gia KHOP cua testnet giat xa gia mark hon 5%
    o 188 nen 15m trong khi san that khong he co; gia mark cua testnet lech san that <= 0,3%.
    26/12 hai cu giat nhu vay lam SL cua ADA chay oan (san tu choi lenh dong, vi the mat SL).
    """
    t = str(trigger or "auto").strip().lower()
    if t == "auto":
        return "mark" if testnet else "last"
    if t not in WORKING_TYPES:
        raise ValueError("PROTECT_TRIGGER must be auto | mark | last")
    return t


def _tune_session(cli) -> None:
    """Nới connection pool của `requests` (mặc định 10 → 32).

    Vì sao (11/10): quét ~460 cặp với `SCAN_WORKERS=16` làm pool đầy ⇒ log đầy
    `Connection pool is full, discarding connection: fapi.binance.com` ⇒ request bị chậm/bỏ,
    vòng quét kéo dài (đo được > 4 phút cho 1 vòng LIVE).
    """
    try:
        from requests.adapters import HTTPAdapter
        ad = HTTPAdapter(pool_connections=32, pool_maxsize=32, max_retries=2)
        cli.session.mount("https://", ad)
        cli.session.mount("http://", ad)
    except Exception:  # noqa: BLE001
        pass


WEIGHT_LIMIT_1M = 2400        # Binance USDⓈ-M: tran weight 1 phut / IP
WEIGHT_SOFT_PCT = 0.75        # >= 75% tran => tu nghi cho het phut (B-062)


def weight_used(headers) -> int:
    """`X-MBX-USED-WEIGHT-1M` tu header tra ve (0 = khong doc duoc).

    (19/11, B-062) Do that: moi lan ban IP het han, vong quet 40 cap tiep theo
    cham `-1003` NGAY va Binance **cong them 40 phut** — vi tai trong IP dang
    sat tran khi vong moi bat dau (2 instance + hoi dong + cong cu cung 1 IP).
    Doc header nay de tu nghi TRUOC khi bi chan, thay vi bi chan roi moi nghi.
    """
    try:
        h = {str(k).lower(): v for k, v in dict(headers or {}).items()}
        return int(float(h.get("x-mbx-used-weight-1m") or 0))
    except Exception:  # noqa: BLE001
        return 0


def throttle_seconds(used: int, limit: int = WEIGHT_LIMIT_1M,
                     pct: float = WEIGHT_SOFT_PCT, now: float = None) -> float:
    """So giay can nghi de tran weight reset (0 = duoc chay tiep)."""
    try:
        if not limit or float(used) < float(limit) * float(pct):
            return 0.0
        t = float(now if now is not None else time.time())
        frac = t % 60.0
        if frac <= 1.0:              # cua so weight VUA reset ⇒ khong can nghi
            return 0.0
        return max(1.0, 60.0 - frac)
    except Exception:  # noqa: BLE001
        return 0.0


def save_api_ban(base_dir, until: float, reason: str = "API_BAN") -> float:
    """Ghi moc bi san chan IP vao `<base>/logs/api_ban.json` — CHI TANG (B-044/B-059/B-063).

    (19/11) Truoc day CHI bot ghi file nay. Cong cu (`orders_audit`,
    `arm_protection`) cham `-1003` thi khong ai ghi ⇒ lan sau van goi tiep ⇒ ban dai
    them (do that: 11:18 -> 11:59 chi vi 1 request doc). Nay moi duong deu ghi.
    """
    import json
    from pathlib import Path as _P
    p = _P(base_dir) / "logs" / "api_ban.json"
    old = 0.0
    try:
        old = float((json.loads(p.read_text(encoding="utf-8")) or {}).get("until") or 0.0)
    except Exception:  # noqa: BLE001
        old = 0.0
    until = float(until or 0.0)
    if until <= old:
        return old
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = str(p) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"until": until, "reason": reason, "ts": time.time(),
                       "readable": time.strftime("%Y-%m-%d %H:%M:%S",
                                                 time.localtime(until))},
                      f, ensure_ascii=False, indent=1)
        import os as _os
        _os.replace(tmp, p)
    except Exception:  # noqa: BLE001
        return old
    return until


def note_error_ban(base_dir, err) -> float:
    """`err` la ban IP (`-1003`/`418`) ⇒ ghi moc vao `logs/api_ban.json`. Tra moc (0 = khong)."""
    try:
        cls = classify_error(err)
        if str(cls.get("code")) == "API_BAN" and float(cls.get("ban_until") or 0.0) > 0:
            return save_api_ban(base_dir, float(cls["ban_until"]), "API_BAN")
    except Exception:  # noqa: BLE001
        pass
    return 0.0


class BinanceFutures:
    def __init__(self, api_key: str = "", api_secret: str = "", testnet: bool = True,
                 dry_run: bool = True, protect_trigger: str | None = None):
        self.dry_run = dry_run
        self.testnet = testnet
        self.protect_trigger = protect_price_type(protect_trigger, testnet)   # (B-114)
        self._client = None
        self._public = None
        self.last_error: str = ""   # loi cuoi cung khi doc/ghi (de chan doan -2015...)
        self._hedge: bool | None = None   # None = chua do; xem hedge_mode()
        # (20/10) San co the TU CHOI `reduceOnly` cho lenh MARKET (`-2022`; do that tren
        # demo: qty=1 tren vi the 31 hop dong van bi tu choi). Ghi nho trong phien de lan
        # dong sau di thang duong "qty chinh xac" (xem `close_position`/`_close_exact`).
        self._ro_market_rejected: bool = False
        # (15/11) Bo nen DANG HINH THANH (no-lookahead). Mac dinh BAT; tat bang env khi can so sanh.
        self.drop_forming: bool = str(os.getenv("DROP_FORMING_CANDLE", "true")).strip().lower() \
            in ("1", "true", "yes", "y", "on")
        try:
            import ccxt  # type: ignore
            self._public = ccxt.binance({"options": {"defaultType": "future"},
                                         "enableRateLimit": True})
            _tune_session(self._public)
            if not dry_run:
                self._client = ccxt.binance({
                    "apiKey": api_key, "secret": api_secret,
                    "options": {"defaultType": "future"},
                    "enableRateLimit": True,
                })
                _tune_session(self._client)
                if testnet:
                    # Binance da khai tu Futures testnet (testnet.binancefuture.com).
                    # Che do paper-trading moi: Demo Trading (demo.binance.com)
                    # + key tao tu demo.binance.com + enable_demo_trading(True).
                    try:
                        self._client.enable_demo_trading(True)
                    except Exception:
                        self._client.set_sandbox_mode(True)  # fallback cu

        except ImportError:
            self._public = None  # che do offline/demo, dung candles_provider

    def fetch_ohlcv(self, symbol: str, timeframe: str = "15m", limit: int = 200) -> pd.DataFrame:
        """OHLCV + cache tang dan (11/10): quet ~460 cap thi KHONG the refetch
        day du moi vong (weight ~916-2300/vong -> rate-limit -> FETCH_TIMEOUT).
        Vong dau lay day du; cac vong sau chi ghep phan duoi (8 nen, weight 1)
        -> ~458 weight/vong, khong can chet IP.

        - Timeframe cao (1h/4h/1d): nen chi xuong 1 cai moi gio -> TTL 900s de
          mtf khong phai fetch moi vong (cat ~1/2 so request moi vong).
        - Fetch loi thi 'cache loi' 120s: khong retry full-fetch lien tuc moi
          vong (retry-storm lam chet IP; symbol se duoc thu lai vong sau).

        Thread-safe-ish (GIL): worst-case 2 luong fetch trung 1 cap — khong sai data.
        """
        src = self._client if self._client is not None else self._public
        if src is None:
            raise RuntimeError("khong co ccxt / mang - dung demo.py offline")
        cache = getattr(self, "_ohlcv_cache", None)
        if cache is None:
            cache = {}
            self._ohlcv_cache = cache
        key = (symbol, timeframe)
        ent = cache.get(key)
        now = time.monotonic()
        m = re.search(r"(\d+)([a-z])$", str(timeframe))
        slow_tf = bool(m) and (m.group(2) in "hdw" or (m.group(2) == "m" and int(m.group(1)) >= 60))
        fresh_sec = 900.0 if slow_tf else 45.0      # 1h+ : nen xuong cham, 15p/vong
        merge_sec = 86400.0 if slow_tf else 3600.0
        if ent is not None:
            if "err" in ent:
                if now - ent["ts"] < 120.0:
                    raise RuntimeError("fetch %s that bai gan day (cooldown): %s"
                                       % (symbol, ent["err"][:80]))
                ent = None                          # het cooldown -> thu lai
        if ent is not None and now - ent["ts"] < fresh_sec:
            # Moi bam gan day: dung lai, khong goi san.
            return ent["df"].copy()
        if ent is not None and now - ent["ts"] < merge_sec:
            # Cap nhat tang dan: lay 8 nen moi nhat, ghep vao, cat bo nen cu.
            try:
                tail_raw = src.fetch_ohlcv(symbol, timeframe, limit=8)
                tdf = pd.DataFrame(tail_raw, columns=["ts", "open", "high", "low", "close", "volume"])
                tdf["ts"] = pd.to_datetime(tdf["ts"], unit="ms")
            except Exception as e:  # noqa: BLE001
                cache[key] = {"err": str(e), "ts": now}
                raise
            df = pd.concat([ent["df"], tdf], ignore_index=True)
            df = (df.drop_duplicates(subset=["ts"], keep="last")
                    .sort_values("ts").tail(limit).reset_index(drop=True))
        else:
            try:
                raw = src.fetch_ohlcv(symbol, timeframe, limit=limit)
            except Exception as e:  # noqa: BLE001
                cache[key] = {"err": str(e), "ts": now}
                raise
            df = pd.DataFrame(raw, columns=["ts", "open", "high", "low", "close", "volume"])
            df["ts"] = pd.to_datetime(df["ts"], unit="ms")
        # (15/11, RESEARCH_1115 muc 2) NO-LOOKAHEAD: bo NEN DANG HINH THANH.
        # Nen cuoi tu ccxt co the la nen dang chay (close chua chot) ⇒ chi so/score tinh tren du lieu
        # nua voi, va "gia vao lenh" khong tai lap duoc. Bo nen do ⇒ moi quyet dinh chi dung nen DA DONG.
        # Tat bang `DROP_FORMING_CANDLE=false` neu can so sanh hanh vi cu.
        if bool(getattr(self, "drop_forming", True)):
            try:
                from freshness import tf_seconds as _tf_sec
                _cut = pd.Timestamp.now(tz="UTC").tz_localize(None) - pd.Timedelta(
                    seconds=float(_tf_sec(timeframe)))
                _closed = df[df["ts"] <= _cut]
                if len(_closed) >= 2:
                    df = _closed.reset_index(drop=True)
            except Exception:  # noqa: BLE001
                pass                                  # loi tinh toan thi GIU nguyen (khong lam mat du lieu)
        cache[key] = {"df": df.copy(), "ts": time.monotonic()}
        # (19/11, B-062) TU NGHI khi tai trong IP gan tran: ban IP het han ma quet tiep
        # 40 cap ⇒ cham `-1003` ngay va bi cong them 40 phut (do that 19/11: 11:18 -> 11:59).
        # Doc header THAT tu lan goi vua roi; khong doc duoc (0) thi khong lam gi.
        try:
            _w = weight_used(getattr(src, "last_response_headers", None))
            _nghi = throttle_seconds(_w)
            if _nghi > 0:
                time.sleep(_nghi)
        except Exception:  # noqa: BLE001
            pass
        return df.copy()

    def signal_klines(self, symbol: str) -> dict:
        """(B-099) Nen 15m cua san THAT kem khoi luong mua chu dong — CHI de phan tich.

        Vi sao: tren TESTNET `fetch_ohlcv` doc nen cua san DEMO, noi khoi luong khong lien quan gi
        thi truong that (do 24/12: ALT demo 0,115 lan trung binh, that 8,651) va rau nen lech toi
        3,7% ⇒ volume/VWAP/VWMA/mau nen la nhieu. Lenh van khop tren san demo; chi TIN HIEU doc
        tu san that. Lay day du 1 lan (weight 10), sau do chi ghep phan duoi (weight 1).
        """
        if self._public is None:
            raise RuntimeError("khong co ccxt / mang")
        ent = self.__dict__.setdefault("_kl_cache", {}).setdefault(
            symbol, {"k": None, "at": 0.0, "err": "", "err_at": 0.0})
        now = time.time()
        if ent["err"] and now - ent["err_at"] < 120.0:
            raise RuntimeError("nen that %s vua loi (cho 120s): %s" % (symbol, ent["err"]))
        if ent["k"] is not None and now - ent["at"] < 45.0:
            return ent["k"]

        def get(n: int) -> dict:
            rows = self._public.fapiPublicGetKlines(
                {"symbol": symbol.split(":")[0].replace("/", ""), "interval": "15m", "limit": n})
            return entry_model.parse_klines(rows, now * 1000.0)

        try:
            k = None
            if ent["k"] is not None:
                miss = int((now * 1000.0 - ent["k"]["ts"][-1]) // entry_model.BAR_MS) + 2
                if miss < entry_model.FULL_BARS:
                    k = entry_model.merge_klines(ent["k"], get(miss))
            if k is None:                      # lan dau, hoac bo lau qua / chuoi bi ho
                k = get(entry_model.FULL_BARS)
            if not len(k["ts"]):
                raise ValueError("san khong tra nen nao")
        except Exception as e:  # noqa: BLE001
            ent["err"], ent["err_at"] = str(e)[:160] or type(e).__name__, now
            raise
        ent["k"], ent["at"], ent["err"] = k, now, ""
        _nghi = throttle_seconds(weight_used(getattr(self._public, "last_response_headers", None)))
        if _nghi > 0:                          # cung luat voi `fetch_ohlcv` (B-062)
            time.sleep(_nghi)
        return k

    def klines_cached(self) -> dict:
        """{cap: nen that dang co trong bo nho} — khong goi san."""
        return {s: e["k"] for s, e in list(getattr(self, "_kl_cache", {}).items())
                if e["k"] is not None}

    def last_price(self, symbol: str) -> float:
        src = self._client if self._client is not None else self._public
        ticker = src.fetch_ticker(symbol)
        return float(ticker["last"])

    def mark_price(self, symbol: str) -> float:
        """(B-114) Gia mark: gia tham chieu san tinh tu nhieu san, khong giat theo mot lenh lon."""
        src = self._client if self._client is not None else self._public
        px = float(src.fapiPublicGetPremiumIndex({"symbol": to_raw_symbol(symbol)})["markPrice"])
        if not px > 0:                         # 0 / NaN = san chua co gia mark
            raise ValueError("gia mark %s khong hop le: %s" % (symbol, px))
        return px

    # ---- HEDGE / ONE-WAY: tai khoan LIVE co the o che do 2 chieu ----------------

    def hedge_mode(self, ttl: float = 300.0) -> bool:
        """Tai khoan dang o HEDGE (dual position side) hay ONE-WAY?

        Vi sao can (loi that 09/10 16:45): lenh KHONG co `positionSide` bi tu choi
        `-4061 Order's position side does not match user's setting` khi tai khoan o HEDGE.
        Tai khoan DEMO la one-way nen bot chay duoc, sang LIVE (hedge) thi moi lenh hong.
        Tu do 1 lan roi nho; loi mang -> coi nhu one-way (giu hanh vi cu).

        (19/11, B-064) Do that: che do tai khoan BI DOI (hedge -> one-way) trong khi bot
        dang chay ⇒ cache `_hedge=True` VINH VIEN ⇒ **moi lenh vao + moi lenh SL/TP deu
        `-4061`** (22 lan/vong, 2 vi the LIVE khong co bao ve nao). Nay: cache co TTL
        (mac dinh 300s) va `-4061` lam cache bi xoa ngay (retry 1 lan).
        """
        fresh = (time.time() - float(getattr(self, "_hedge_ts", 0.0))) < float(ttl)
        known = self._hedge
        if known is not None and fresh:
            return bool(known)
        self._hedge = False
        try:
            if self._client is not None:
                r = self._client.fapiPrivateGetPositionSideDual()
                self._hedge = bool((r or {}).get("dualSidePosition"))
        except Exception:  # noqa: BLE001
            self._hedge = bool(known)      # (28/12, B-118) mat mang: giu dieu da biet, dung doan
        self._hedge_ts = time.time()
        return bool(self._hedge)

    def _invalidate_hedge(self) -> None:
        """Xoa cache che do tai khoan (dung khi san tra `-4061`, B-064)."""
        self._hedge = None
        self._hedge_ts = 0.0

    def _pos_side(self, direction: str) -> dict:
        """`{"positionSide": ...}` khi tai khoan HEDGE; rong khi ONE-WAY.

        HEDGE: moi lenh phai khai bao phia vi the; va KHONG duoc gui `reduceOnly`.
        """
        if not self.hedge_mode():
            return {}
        return {"positionSide": "LONG" if str(direction).upper() == "LONG" else "SHORT"}

    def fetch_balance_usdt(self) -> float | None:
        """So du USDT futures thuc te. Tra None neu khong doc duoc."""
        src = self._client if self._client is not None else self._public
        if src is None:
            return None
        try:
            bal = src.fetch_balance()
            info = bal.get("info") or {}
            for key in ("totalMarginBalance", "totalWalletBalance"):
                try:
                    v = float(info.get(key, "nan"))
                    if v == v:  # not NaN
                        return v
                except (TypeError, ValueError):
                    continue
            usdt = bal.get("USDT") or {}
            for key in ("total", "free"):
                try:
                    v = float(usdt.get(key, "nan"))
                    if v == v:
                        return v
                except (TypeError, ValueError):
                    continue
        except Exception as e:  # noqa: BLE001
            # Ghi lai loi THAT (khong nuot) — thieu dong nay thi log chi co
            # "khong doc duoc" va khong biet -2015 (key/IP/quyen) hay -1021 (le gio).
            self.last_error = "%s: %s" % (type(e).__name__, str(e)[:220])
            return None
        self.last_error = "response khong co truong so du USDT"
        return None

    def qty_step(self, symbol: str) -> float:
        """Buoc khoi luong nho nhat cua san (tick size cua qty). 0.0 = khong doc duoc.

        Vi sao (21/10): khi von nho + SL rong, phai NANG qty len dung `minNotional`
        (`turbo_demo.qty_for_min_notional`). Dung tick THAT de lam tron len chinh xac —
        ban truoc "do" bang cach tang dan nen notional bi gap doi (380 thay vi 191).
        """
        src = self._client if self._client is not None else self._public
        if src is None:
            return 0.0
        try:
            src.load_markets()
            m = src.market(symbol) or {}
            p = (m.get("precision") or {}).get("amount")
            return float(p or 0.0)
        except Exception:  # noqa: BLE001
            return 0.0

    def quantize_qty(self, symbol: str, qty: float) -> float:
        """Cat qty theo precision + min/max amount cua san.

        (12/10) Them kep MAX: truoc day chi kep min nen cap co `maxQty` nho
        (vd 1000PEPE/1000BONK...) bi san tra `-4005 Quantity greater than max
        quantity` -> mat co hoi vao lenh + log on. Kep ve max la AN TOAN hon
        (vi the nho hon du dinh = rui ro thap hon, khong bao gio lon hon).
        """
        src = self._client if self._client is not None else self._public
        if src is None:
            return round(qty, 6)
        try:
            markets = src.load_markets()
            m = markets.get(symbol)
            if not m:
                return round(qty, 6)
            q = float(src.amount_to_precision(symbol, qty))
            lim = ((m.get("limits") or {}).get("amount") or {})
            max_amt = lim.get("max")
            if max_amt and q > float(max_amt):
                q = float(src.amount_to_precision(symbol, float(max_amt)))
            min_amt = lim.get("min")
            if min_amt and q < float(min_amt):
                return 0.0
            return q
        except Exception:
            return round(qty, 6)

    def set_leverage(self, symbol: str, leverage: int) -> None:
        if self._client is None or self.dry_run:
            return
        try:
            self._client.set_leverage(leverage, symbol)
        except Exception:
            pass

    def set_margin_mode(self, symbol: str, mode: str = "ISOLATED") -> bool:
        """Dat margin type cho 1 cap (ISOLATED/CROSS) — goi NGAY TRUOC khi vao lenh.

        (16/10) Vi sao: hoi dong (phieu VETO cua `qwen3.7-plus`) canh bao tai khoan LIVE
        chi ~41 USDT ma dang co vi the **CROSS** do NGUOI DUNG mo (`BTW`) => vi the do
        **chieu margin chung** voi vi the cua bot, trong khi phep tinh rui ro cua bot
        khong biet no ton tai. Isolated tach margin tung vi the => vi the nguoi dung
        khong the keo vi the cua bot vao thanh ly (va nguoc lai).

        LUU Y: Binance CHI cho doi khi cap do KHONG con vi the va KHONG con lenh cho =>
        vi vay phai goi luc cap con phang (ngay truoc lenh vao). `-4046` = dang dung roi.
        KHONG nem loi (fail-open): khong doi duoc thi bot van vao lenh nhu cu.
        """
        mode = str(mode or "").strip().upper()
        if mode not in ("ISOLATED", "CROSS"):
            return False
        if self._client is None or self.dry_run:
            return False
        try:
            self._client.set_margin_mode(mode.lower(), symbol)
            return True
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if "-4046" in msg or "No need to change" in msg:
                return True                       # da o dung che do mong muon
            return False

    def market_entry(self, symbol: str, direction: str, qty: float,
                     cid: str | None = None) -> dict:
        side = "buy" if direction == "LONG" else "sell"
        if self._client is None or self.dry_run:
            return {"symbol": symbol, "side": side, "qty": qty, "dry_run": True}
        params = {"newClientOrderId": cid or _cid("entry")}
        params.update(self._pos_side(direction))
        try:
            return self._client.create_market_order(symbol, side, qty, params=params)
        except Exception as e:  # noqa: BLE001
            # (19/11, B-064) `-4061` = che do tai khoan da DOI ⇒ xoa cache va thu lai 1 lan
            if "-4061" not in str(e):
                raise
            self._invalidate_hedge()
            params = {"newClientOrderId": cid or _cid("entry")}
            params.update(self._pos_side(direction))
            return self._client.create_market_order(symbol, side, qty, params=params)

    def stop_tp_orders(self, symbol: str, direction: str, qty: float, sl: float,
                       tp: float, cid_prefix: str = "sg",
                       cancel_first: bool = True,
                       legs: tuple | None = None) -> dict:
        """Arm SL/TP.

        P0-5: `cancel_first=True` HUY het lenh treo cu truoc khi arm -> khong con
        tinh trang 2-4 lenh STOP/TP chong nhau (partial/BE/trail cu goi lai nhieu
        lan, va lenh cu co the kich hoat dong nham vi the MOI mo sau do).
        P0-4: moi lenh co clientOrderId rieng.

        (23/11, B-072) `legs`: chi dat cac chan duoc yeu cau, vd `("tp",)` khi vi the
        da co SL. Truoc day ham nay LUON dat ca 2 ⇒ vi the "nua bao ve" khong bao gio
        duoc va chan thieu (do that: SOL LIVE co 1 lenh).
        """
        if self._client is None or self.dry_run:
            return {"sl": sl, "tp": tp, "dry_run": True}
        close_side = "sell" if direction == "LONG" else "buy"
        try:
            return self._arm_protection(symbol, direction, close_side, qty, sl, tp,
                                        cid_prefix, cancel_first, legs)
        except Exception as e:  # noqa: BLE001
            # (19/11, B-064) che do tai khoan DOI ⇒ SL/TP hong het (`-4061`) ⇒ thu lai 1 lan
            if "-4061" not in str(e):
                raise
            self._invalidate_hedge()
            return self._arm_protection(symbol, direction, close_side, qty, sl, tp,
                                        cid_prefix, cancel_first, legs)

    def _arm_protection(self, symbol: str, direction: str, close_side: str,
                        qty: float, sl: float, tp: float, cid_prefix: str,
                        cancel_first: bool, legs: tuple | None = None) -> dict:
        ps = self._pos_side(direction)   # HEDGE: bat buoc co positionSide (khong dung reduceOnly)
        out: dict = {"cancelled": self.cancel_symbol_orders(symbol) if cancel_first else None}
        want = tuple(legs) if legs else ("sl", "tp")
        for tag, otype, price in (("sl", "STOP_MARKET", sl), ("tp", "TAKE_PROFIT_MARKET", tp)):
            if tag not in want:
                continue
            base = {"stopPrice": price,
                    "workingType": WORKING_TYPES[getattr(self, "protect_trigger", "last")],
                    "newClientOrderId": _cid(cid_prefix + tag)}
            base.update(ps)
            p_qty = dict(base)
            p_close = dict(base)
            if ps:
                # HEDGE: `reduceOnly` KHONG duoc phep -> dong bang closePosition/positionSide.
                p_close["closePosition"] = True
                try:
                    out[tag + "_order"] = self._client.create_order(
                        symbol, otype, close_side, None, params=p_close)
                except Exception as e1:  # noqa: BLE001
                    # (B-064) che do SAI: de tang ngoai xu ly. (B-120) mat mang: lenh co the DA vao,
                    # dat them kieu thu hai la 2 lenh chong nhau.
                    if "-4061" in str(e1) or not order_rejected(e1):
                        raise
                    out[tag + "_order"] = self._client.create_order(
                        symbol, otype, close_side, qty, params=p_qty)
            else:
                p_qty["reduceOnly"] = True
                try:
                    out[tag + "_order"] = self._client.create_order(
                        symbol, otype, close_side, qty, params=p_qty)
                except Exception as e2:  # noqa: BLE001
                    if "-4061" in str(e2) or not order_rejected(e2):      # nhu tren
                        raise
                    # fallback: closePosition=True (khong truyen quantity -> tranh -1106)
                    p_close["closePosition"] = True
                    out[tag + "_order"] = self._client.create_order(
                        symbol, otype, close_side, None, params=p_close)
        return out

    def close_position(self, symbol: str, direction: str, qty: float,
                       cid: str | None = None) -> dict:
        """Dong vi the bang lenh MARKET.

        (20/10) `-2022 ReduceOnly Order is rejected` — DO THAT tren API THAT:

          1. `reduceOnly=True` MARKET bi tu choi **VO DIEU KIEN** (ca khi qty=1 tren vi the
             31 hop dong) ⇒ day la ly do that cua "hang chuc lan -2022/ngay" (20/10:
             **157 lan**, 13 lan `monitor ... failed` ⇒ **kill-switch TRIP oan** "7
             consecutive API errors" luc 09:06, roi `_flatten` dong 16 vi the ma KHONG
             dong duoc vi the nao ⇒ so sach sach trong khi san van giu 16 vi the).
          2. `closePosition=true` cung KHONG dung duoc cho MARKET: `-4136 Target strategy
             invalid for orderType MARKET,closePosition true`.
          3. Cach DUY NHAT dong duoc: lenh MARKET **khong `reduceOnly`** voi qty DUNG BANG
             vi the that (do lai tu san) — da kiem chung: FILLED, vi the 31 -> 0.
          4. Neu vi the da ve 0 (SL/TP tren san khop TRUOC khi bot kip dong) ⇒ `-2022`
             va day **khong phai loi**: tra `already_closed` (coi nhu DA DONG).

        Vi vay: thu `reduceOnly` truoc (an toan nhat, dung duoc o moi truong cho phep);
        gap `-2022` ⇒ chuyen sang `_close_exact()` (qty lay TU SAN, khong reduceOnly, va
        DOC LAI sau khi dong de bat truong hop vi the lat chieu).
        """
        side = "sell" if direction == "LONG" else "buy"
        if self._client is None or self.dry_run:
            return {"symbol": symbol, "side": side, "qty": qty, "dry_run": True}
        try:
            return self._close_market(symbol, direction, side, qty, cid)
        except Exception as e:  # noqa: BLE001
            # (28/12, B-118) nho sai che do tai khoan ⇒ xoa cache, thu lai 1 lan (nhu lenh vao va
            # SL/TP, B-064). Do that LIVE 20/11: SOL khong dong duoc vi `-4061`.
            if "-4061" not in str(e):
                raise
            self._invalidate_hedge()
            return self._close_market(symbol, direction, side, qty)

    def _close_market(self, symbol: str, direction: str, side: str, qty: float,
                      cid: str | None = None) -> dict:
        ps = self._pos_side(direction)
        params: dict = {"newClientOrderId": cid or _cid("close")}
        if ps:
            params.update(ps)          # HEDGE: positionSide thay cho reduceOnly
        elif not self._ro_market_rejected:
            params["reduceOnly"] = True
        else:
            # Da biet san tu choi `reduceOnly` cho MARKET (memo trong phien) -> di thang
            # duong "qty chinh xac", khong ton 1 request chac chan that bai moi lan dong.
            return self._close_exact(symbol, direction, side, qty, ps, None)
        try:
            return self._client.create_market_order(symbol, side, qty, params=params)
        except Exception as e:  # noqa: BLE001
            if not is_reduce_only_rejected(e):
                raise
            self._ro_market_rejected = True
            return self._close_exact(symbol, direction, side, qty, ps, e)

    def _close_exact(self, symbol: str, direction: str, side: str, qty: float,
                     ps: dict, err) -> dict:
        """Dong vi the khi `reduceOnly` khong dung duoc (hoac vua bi tu choi `-2022`).

        AN TOAN (vi sao khong the "lat chieu"): qty lay **tu san** (`position_qty` theo
        DUNG phia) va `q2 = min(quantize(qty_san), qty_yeu_cau)` — lenh chi co the GIAM
        vi the, khong bao gio lon hon vi the dang co. Sau khi gui, DOC LAI:
        `left_qty` > 0 ⇒ bao con du (so sach lech); phia KIA co vi the ⇒ `flipped`
        (SL dong dung luc gui ⇒ lenh mo nguoc chieu) — `bot._send_close` dong lai DUNG 1 LAN
        (B-118: `adopt` khong con nhan vi the la, de do la vi the khong SL khong ai quan ly).
        """
        left = self.position_qty(symbol, direction=direction)
        if left is None:
            raise err if err is not None else RuntimeError(
                "khong doc duoc vi the %s -> khong doan de dong" % symbol)
        if left <= 0:
            return {"symbol": symbol, "side": side, "qty": qty,
                    "already_closed": True, "left_qty": left,
                    "reason": str(err)[:200] if err is not None else ""}
        want = min(float(left), float(qty))
        if 0 < left - want < 0.999999 * self.qty_step(symbol):
            want = float(left)         # (B-123) so sach lech duoi 1 buoc khoi luong: dong ca phan le
        q2 = self.quantize_qty(symbol, want) or want
        if q2 > want:
            q2 = want                  # khong bao gio gui lon hon y dinh/vi the
        if q2 <= 0:
            raise err if err is not None else RuntimeError("qty dong <= 0 cho %s" % symbol)
        params = {"newClientOrderId": _cid("clr")}
        params.update(ps)
        out = self._client.create_market_order(symbol, side, q2, params=params)
        res = dict(out) if isinstance(out, dict) else {"order": out}
        after = self.position_qty(symbol, direction=direction)
        res.update({"qty": q2, "closed_without_reduce_only": True, "left_qty": after,
                    "before_qty": left,
                    "reduce_only_error": str(err)[:200] if err is not None else ""})
        if after is None:
            res["verify_failed"] = True
        elif after > 0:
            res["left_over"] = after
        # Vi the LAT CHIEU chi co the xay ra o ONE-WAY (HEDGE: lenh co `positionSide`
        # chi tac dong len DUNG phia, khong the lat). Khi do phia KIA co vi the ⇒ lenh
        # cua ta da mo nguoc chieu (SL khop dung luc gui) ⇒ bao DONG.
        if not self.hedge_mode() and (after is None or after <= 0):
            other = "SHORT" if str(direction).upper() == "LONG" else "LONG"
            opp = self.position_qty(symbol, direction=other)
            if opp:
                res["flipped"] = other
                res["flipped_qty"] = opp
        return res

    # ---- P0-1/P0-5: doc trang thai THAT tren san -------------------------------

    def cancel_symbol_orders(self, symbol: str) -> dict:
        """Huy moi lenh CUA BOT dang treo o symbol (best-effort, khong nem loi).

        (01/01/2027, B-126) Chi lenh cua bot. Truoc day goi hai lenh "xoa sach ca cap" cua san nen SL/TP
        nguon khac gan them (hoac lenh dat tay) cung mat theo moi khi bot dong hay dat lai SL/TP.
        (12/10) Huy CA lenh dieu kien o Algo Order API. Truoc day chi goi
        `cancel_all_orders` (endpoint lenh THUONG) -> lenh SL/TP nam o algo
        KHONG BAO GIO duoc huy: vi the dong xong van con STOP/TP treo, co the
        kich hoat va dong/mo nham vi the sau nay.
        """
        if self._client is None or self.dry_run:
            return {"symbol": symbol, "cancelled": 0, "dry_run": True}
        n = 0
        err = None
        try:
            for o in self._client.fetch_open_orders(symbol) or []:
                if own_order(o):
                    self._client.cancel_order(o.get("id"), symbol)
                    n += 1
        except Exception as e:  # noqa: BLE001
            err = str(e)[:200]
        n_algo, aerr = self._cancel_algo(symbol)
        out = {"symbol": symbol, "cancelled": n + n_algo, "cancelled_algo": n_algo}
        if err:
            out["error"] = err
        if aerr:
            out["error_algo"] = aerr
        return out

    def cancel_ids(self, symbol: str, cids) -> int:
        """(29/12, B-124) Huy DUNG cac lenh dieu kien cua bot theo clientOrderId. Tra so lenh huy duoc."""
        want, n = {str(c) for c in cids or () if c}, 0
        for o in (self.algo_orders(symbol) if want else ()):
            if str(o.get("clientOrderId")) in want:
                try:
                    self._client.fapiPrivateDeleteAlgoOrder({"algoId": o.get("id")})
                    n += 1
                except Exception:  # noqa: BLE001  (vua khop / da huy)
                    pass
        return n

    def _cancel_algo(self, symbol: str) -> tuple:
        """Huy lenh dieu kien CUA BOT dang treo o 1 symbol. Tra (so lenh, loi)."""
        try:
            mine = [o for o in self.algo_orders(symbol, raise_on_error=True) if own_order(o)]
        except Exception as e:  # noqa: BLE001
            return 0, str(e)[:200]
        n, err = 0, None
        for o in mine:
            try:
                self._client.fapiPrivateDeleteAlgoOrder({"algoId": o.get("id")})
                n += 1
            except Exception as e:  # noqa: BLE001  (vua khop / da huy: van phai huy lenh con lai)
                err = str(e)[:200]
        return n, err

    def algo_orders(self, symbol: str | None = None,
                    raise_on_error: bool = False) -> list:
        """Lenh cho DIEU KIEN dang treo (Algo Order API `/fapi/v1/algoOrder`).

        Vi sao can (12/10): Binance chuyen lenh dieu kien sang Algo Order API.
        ccxt `fetch_open_orders()` chi tra lenh THUONG -> tra `[]` du tai khoan
        dang co hang tram lenh SL/TP treo. Hau qua THAT (do duoc 12/10):
        LIVE co **200** lenh algo (TESTNET 100) trong khi `fetch_open_orders`
        bao 0 -> bot tuong "chua co bao ve" nen RE-ARM moi 60s
        (`cancel_first=False`) => tich tu trung lap, cham tran stop-order =>
        `-4045` => khong dat duoc bao ve MOI nua.

        Tra dict da chuan hoa: id/symbol(ccxt)/type/stopPrice/clientOrderId/algo/ts.
        """
        out: list = []
        if self._client is None or self.dry_run:
            return out
        fn = getattr(self._client, "fapiPrivateGetOpenAlgoOrders", None)
        if fn is None:
            return out
        try:
            params = {"symbol": to_raw_symbol(symbol)} if symbol else {}
            for o in (fn(params) or []):
                st = str((o or {}).get("algoStatus") or "NEW").upper()
                if st not in ("NEW", "WORKING", "PENDING", ""):
                    continue          # da huy/khop -> khong tinh la dang treo
                out.append({"id": o.get("algoId"),
                            "symbol": to_ccxt_symbol(o.get("symbol")),
                            "type": o.get("orderType") or o.get("algoType") or "",
                            "stopPrice": o.get("triggerPrice"),
                            "clientOrderId": o.get("clientAlgoId"),
                            "algo": True,
                            "ts": o.get("createTime") or 0})
        except Exception as e:  # noqa: BLE001
            self.last_error = "algoOrders: %s" % str(e)[:200]
            # (22/11, B-071) `raise_on_error`: nguoi goi CAN biet "doc loi" ≠ "khong co lenh".
            # Truoc day loi bi nuot ⇒ `fetch_protection` tra (None, None) ⇒ `_rearm_missing`
            # tuong thieu bao ve ⇒ dat THEM 1 cap nua (do that: ETH LIVE co 4 lenh SL/TP).
            if raise_on_error:
                raise
        return out

    def foreign_activity(self, symbol: str) -> str:
        """Nguon KHAC (nguoi/bot khac) dang co mat o `symbol`? '' = trong, nguoc lai = ly do.

        Goi NGAY TRUOC khi mo lenh, luc bot KHONG giu cap nay (B-089) ⇒ moi vi the dang mo
        la cua nguon khac; lenh treo la cua nguon khac neu clientOrderId khong bat dau bang
        `glow` (xem `_cid`). Can xet ca LENH CHO: lenh do khop sau khi bot vao la hai nguon
        chung mot vi the, SL/TP cua ben nay dong luon phan cua ben kia.
        Khong doc duoc ⇒ tra ly do (bo qua cap nay, vong sau thu lai) — khong doan.
        """
        if self._client is None or self.dry_run:
            return ""
        try:
            for p in (self._client.fetch_positions([symbol]) or []):
                if str((p or {}).get("symbol")) != symbol:
                    continue
                q = _row_qty(p)
                if q is None:
                    return "khong doc duoc trang thai cap: so luong hong"
                if q > 0:
                    return "co vi the cua nguon khac"
            orders = list(self._client.fetch_open_orders(symbol) or [])
            orders += self.algo_orders(symbol, raise_on_error=True)
        except Exception as e:  # noqa: BLE001
            return "khong doc duoc trang thai cap: %s" % str(e)[:80]
        if any(not own_order(o) for o in orders):
            return "co lenh cho cua nguon khac"
        return ""

    def fetch_positions(self, symbols=None) -> list:
        """Vi the dang mo THAT tren san (ccxt). Loi/dry_run -> [] (khong suy dien)."""
        if self._client is None or self.dry_run:
            return []
        try:
            res = list(self._client.fetch_positions(symbols) or [])
            self.last_error = ""
            return res
        except Exception as e:
            self.last_error = str(e) or type(e).__name__     # B-119: rong = "khong loi" voi nguoi goi
            return []

    def position_qty(self, symbol: str, direction: str | None = None) -> float | None:
        """So hop dong dang mo THUC TE. None = khong doc duoc (khac 0.0 = da dong).

        `direction` (20/10): tai khoan HEDGE co **2 dong LONG/SHORT cho CUNG symbol** —
        khong chi dinh phia thi "dong dau tien khop symbol" co the la **phia KIA**.
        Ket luan sai phia ("vi the da dong") => bot xoa vi the khoi so sach trong khi
        san van giu ⇒ **vi the mo coi khong SL/TP**. Vi vay moi cho can ket luan
        "da dong hay chua" PHAI truyen `direction`.

        Tra None khi: khong doc duoc (mang loi / du lieu hong) HOAC khong the ket luan
        phia (ONE-WAY ma dong tra ve LECH phia). Tra 0.0 khi san xac nhan khong con
        vi the phia do.
        """
        if self._client is None or self.dry_run:
            return None
        want = str(direction).upper() if direction else None
        try:
            rows = [p for p in (self._client.fetch_positions([symbol]) or [])
                    if str((p or {}).get("symbol")) == symbol]
        except Exception:  # noqa: BLE001
            return None
        hedge = self.hedge_mode()
        unknown = False
        ambiguous = False
        for p in rows:
            side = _row_side(p)
            if side is None:
                unknown = True
                continue
            if want is None or side == want:
                return _row_qty(p)
            if not hedge:
                # ONE-WAY: chi co 1 vi the cho 1 cap -> dong lech phia la bat thuong.
                ambiguous = True
        if want is None:
            return None if unknown else 0.0
        if ambiguous or unknown:
            return None
        return 0.0

    def fetch_protection(self, symbol: str) -> dict:
        """SL/TP dang TREO tren san -> {'sl': float|None, 'tp': float|None, 'unknown': bool}.

        Dung khi khoi dong lai: biet vi the con duoc bao ve hay khong.

        (12/10) Doc CA lenh dieu kien o Algo Order API. Truoc day chi doc
        `fetch_open_orders` (lenh thuong) -> luon thay "thieu bao ve" du dang co
        lenh SL/TP treo => `_rearm_missing` dat lai moi 60s => tich tu 200 lenh
        trung tren LIVE (do duoc 12/10) => cham tran stop-order (`-4045`).

        (22/11, B-071) `unknown=True` = **KHONG DOC DUOC** (API loi/chan), KHAC voi
        "khong co bao ve". Nguoi goi KHONG duoc arm lai khi unknown: do that ETH LIVE
        co 4 lenh SL/TP vi mot lan doc algo loi ⇒ bot tuong thieu ⇒ dat them 1 cap.

        (01/01/2027, B-126) Chi tinh lenh CUA BOT: SL nguon khac gan them vao vi the cua bot (TESTNET 01/01)
        khong duoc che mat viec SL cua bot bi mat, cung khong phai la "SL lech gia".
        """
        out: dict = {"sl": None, "tp": None, "unknown": False}
        if self._client is None or self.dry_run:
            return out
        orders: list = []
        unknown = False
        try:
            orders.extend(self._client.fetch_open_orders(symbol) or [])
        except Exception:  # noqa: BLE001
            unknown = True          # (B-071) khong coi la "khong co lenh"
        try:
            orders.extend(self.algo_orders(symbol, raise_on_error=True))
        except Exception:  # noqa: BLE001
            unknown = True
        for o in filter(own_order, orders):
            t = str((o or {}).get("type") or "")
            px = (o.get("stopPrice") or (o.get("info") or {}).get("stopPrice")
                  or (o.get("info") or {}).get("triggerPrice"))
            try:
                px = float(px or 0) or None
            except (TypeError, ValueError):
                px = None
            if not px:
                continue
            if t == "STOP_MARKET":
                out["sl"] = px
            elif t == "TAKE_PROFIT_MARKET":
                out["tp"] = px
        # chi coi la "khong biet" khi THIEU thong tin; thay du ca 2 thi khong can biet
        out["unknown"] = bool(unknown) and not (out["sl"] and out["tp"])
        return out

