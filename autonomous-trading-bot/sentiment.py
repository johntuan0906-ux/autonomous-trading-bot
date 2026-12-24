"""Macro + crypto sentiment MULTI-SOURCE v3 (bao chi/kinh te/chinh tri/xung dot).

Nguon: cac RSS trong `DEFAULT_RSS` (+ CryptoPanic neu co token), doc SONG SONG.
Tin moi weight cao (half-life 6h).
"""
from __future__ import annotations

import calendar
import io
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field

import requests

try:
    import feedparser  # type: ignore
except Exception:  # pragma: no cover
    feedparser = None

try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer  # type: ignore
    _VADER = SentimentIntensityAnalyzer()
except Exception:  # pragma: no cover
    _VADER = None

log = logging.getLogger("sentiment")

# Thu tu co y nghia: `SentimentResult.headlines` lay 10 tin DAU cho `learner.news_features`.
# (24/12, B-096) Da bo cac nguon khong doc duoc: IMF, Coinglass (404), Glassnode (403),
# ForexFactory (lich XML, khong phai RSS) va GDELT (truy van sai cu phap nen chua tung tra
# tin nao; sua cu phap thi 429 sau 18-35s). Chieu 24/12 thay tiep hai nguon chet: UN News (404 sau
# 16s, 4/4 lan) -> BBC World; Investing.com (3/4 lan khong tra loi) -> Guardian Business. Chon hai nguon
# nay vi doc duoc 4/4 lan trong ~1s va gan nhu khong lam lech diem tin (-0,082 so voi -0,084); MarketWatch
# bi loai vi tin doi song ("biet thu 6,8 trieu do") keo diem len 0,05.
DEFAULT_RSS = [
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "https://cointelegraph.com/rss",
    "https://www.federalreserve.gov/feeds/press_all.xml",
    "https://www.ecb.europa.eu/rss/press.html",
    "https://feeds.bbci.co.uk/news/world/rss.xml",
    "https://www.aljazeera.com/xml/rss/all.xml",
    # them theo checklist user: TradingView crypto ideas (bai cua nguoi dung)
    "https://www.tradingview.com/feed/?stream=crypto",
    "https://www.theguardian.com/uk/business/rss",
    "https://news.google.com/rss/search?q=war%20OR%20conflict%20OR%20FED%20rate&hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=crypto%20OR%20bitcoin%20OR%20SEC&hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=FOMC%20OR%20CPI%20OR%20NFP%20OR%20OPEC&hl=en-US&gl=US&ceid=US:en",
]

# (02/10) Thoi gian cho toi da cho MOT lan doc tin (xem `fetch_rss`): doc tin nam trong
# `bot._monitor` = duong BAO VE SL/TP, khong duoc treo. Nguon song tra loi trong ~2,5s.
DEFAULT_BUDGET_SEC = float(os.getenv("SENTIMENT_BUDGET_SEC", "8") or 8)

# (24/12, B-096) Nguon vua loi: dung tam tin da doc gan nhat (toi da KEEP_SEC) de diem khong
# nhay chi vi mot nguon truc trac. Hoi lai ngay vong sau, vi luc moi khoi dong chua co tin cu de
# dung tam; van loi thi nghi 10 phut, 20 phut... toi da 1 gio.
KEEP_SEC = 6 * 3600
RETRY_SEC = 600
RETRY_MAX_SEC = 3600

_BULLISH = ["etf approval", "rate cut", "dovish", "bullish", "adoption",
    "stimulus", "breakthrough", "surge", "rally", "approv", "easing",
    "ceasefire", "peace deal", "recovery", "jobs beat", "soft landing"]
_BEARISH = ["hack", "lawsuit", "sec crackdown", "ban", "rate hike", "hawkish",
    "fud", "crash", "plunge", "fraud", "bankrupt", "exploit", "war",
    "invasion", "airstrike", "missile", "sanctions", "coup", "terror",
    "embargo", "default", "recession", "oil shock", "nuclear"]
# (24/12, B-097) Khop theo TU, khong theo chuoi con: truoc day "war" khop ca "Warsh" (chu
# tich FED), "rewards", "warrants", "Newark" => tin thuong bi ep xuong -0.5 nhu tin chien tranh.
_URGENT = re.compile(
    r"\b(?:war(?:s|fare|time|ships?|planes?|heads?|lords?|zones?)?|coups?)\b"
    r"|\b(?:invasion|airstrike|missile|nuclear|terror|martial law|default|recession|rate hike)")


@dataclass
class SentimentResult:
    score: float
    n_articles: int
    headlines: list
    source: str = "mixed"
    urgent_bearish: int = 0
    ts: float = 0.0             # luc doc duoc tin gan nhat (0 = chua lan nao)


def score_text(text: str) -> tuple:
    text = (text or "").strip()
    if not text:
        return 0.0, False
    t = text.lower()
    urgent = bool(_URGENT.search(t)) and any(k in t for k in _BEARISH)
    if _VADER is not None:
        s = float(_VADER.polarity_scores(text)["compound"])
    else:
        b = sum(1 for k in _BULLISH if k in t)
        x = sum(1 for k in _BEARISH if k in t)
        s = 0.0 if (b == 0 and x == 0) else (b - x) / max(b + x, 1)
    if urgent and s > -0.3:
        s = min(s, -0.5)
    return s, urgent


def _llm_score(texts: list) -> float | None:
    import os
    if os.getenv("USE_LLM_SENTIMENT", "false").lower() not in ("1", "true", "yes"):
        return None
    try:
        from openai import OpenAI  # type: ignore
        client = OpenAI()
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "system", "content": "Score headlines -1..+1. Number only."},
                      {"role": "user", "content": "\n- ".join(texts[:20])}],
            max_tokens=10)
        return max(-1.0, min(1.0, float(resp.choices[0].message.content.strip())))
    except Exception:
        return None


def fetch_cryptopanic(token: str = "", limit: int = 20) -> list:
    if not token:
        return []
    try:
        r = requests.get("https://cryptopanic.com/api/v1/posts/",
            params={"auth_token": token, "public": "true", "kind": "news"}, timeout=10)
        r.raise_for_status()
        return [p.get("title", "") for p in r.json().get("results", [])[:limit] if p.get("title")]
    except Exception:
        return []


def _published(entry) -> float | None:
    """Gio dang tin (epoch); None neu nguon khong ghi."""
    for key in ("published_parsed", "updated_parsed"):
        try:
            ts = getattr(entry, key, None)
            if ts:
                return float(calendar.timegm(ts))
        except Exception:
            continue
    return None


def _weight(published: float | None, now: float) -> float:
    """Tin moi weight cao (half-life 6h), san 0.15; khong ro gio dang -> 0.7."""
    if published is None:
        return 0.7
    return round(max(0.5 ** (max(0.0, now - published) / 3600.0 / 6.0), 0.15), 3)


def _read_feed(url: str, per_feed: int, timeout: float) -> list:
    r = requests.get(url, timeout=timeout, headers={"User-Agent": feedparser.USER_AGENT})
    r.raise_for_status()
    out: list = []
    for e in feedparser.parse(io.BytesIO(r.content)).entries[:per_feed]:
        title = getattr(e, "title", "") or ""
        if title:
            summary = re.sub(r"<[^>]+>", " ", getattr(e, "summary", "") or "")[:300]
            out.append((f"{title}. {summary}".strip(), _published(e)))
    return out


def fetch_rss(feeds: list | None = None, per_feed: int = 8,
              budget_sec: float | None = None) -> tuple:
    """Doc SONG SONG cac nguon: tra (ok, loi) = ({url: [(tin, gio dang)]}, {url: ly do}).

    Khong bao gio cho qua `budget_sec` (mac dinh `SENTIMENT_BUDGET_SEC`): ham nay chay trong
    `bot._monitor` = duong BAO VE SL/TP (02/10: 1 lan doc tin treo ~160s).

    (24/12, B-096) Truoc day doc LAN LUOT trong mot ngan sach chung 15s: chi can news.un.org
    treo la moi nguon phia sau (Al Jazeera, Google News) khong bao gio duoc doc. Nay moi nguon
    mot luong, nguon treo chi mat phan cua chinh no.
    """
    feeds = list(DEFAULT_RSS if feeds is None else feeds)
    if feedparser is None:
        return {}, {u: "thieu feedparser" for u in feeds}
    budget = max(1.0, DEFAULT_BUDGET_SEC if budget_sec is None else float(budget_sec))
    done: dict = {}

    def read(url: str) -> None:
        try:
            done[url] = _read_feed(url, per_feed, budget) or "khong co tin"
        except requests.HTTPError as e:
            done[url] = f"HTTP {e.response.status_code}"
        except Exception as e:  # noqa: BLE001
            done[url] = type(e).__name__

    # daemon: luong con ket o DNS/TLS khong giu tien trinh lai luc bot thoat
    threads = [threading.Thread(target=read, args=(u,), daemon=True) for u in feeds]
    deadline = time.monotonic() + budget
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))
    ok, loi = {}, {}
    for u in feeds:
        got = done.get(u, f"qua {budget:g}s")
        (loi if isinstance(got, str) else ok)[u] = got
    return ok, loi


@dataclass
class _Feed:
    items: list = field(default_factory=list)   # tin cua lan doc duoc gan nhat
    ok_ts: float = 0.0
    err: str = ""
    fails: int = 0
    retry_at: float = 0.0


class SentimentCache:
    def __init__(self, ttl_sec: int = 120, feeds: list | None = None):
        self.ttl = ttl_sec
        self._ts = 0.0
        self._value = SentimentResult(score=0.0, n_articles=0, headlines=[])
        self._feeds = {u: _Feed() for u in (DEFAULT_RSS if feeds is None else feeds)}
        self._bad: list = []

    def _read(self, now: float) -> list:
        """Doc cac nguon den luot; tra [(tin, weight)] cua moi nguon con tin dung duoc."""
        ok, loi = fetch_rss([u for u, f in self._feeds.items() if now >= f.retry_at])
        for u, items in ok.items():
            self._feeds[u] = _Feed(items=items, ok_ts=now)
        for u, why in loi.items():
            f = self._feeds[u]
            f.err = why
            if ok:              # mat mang (khong nguon nao doc duoc) thi khong phat rieng nguon nao
                f.fails += 1
                f.retry_at = now + min(RETRY_MAX_SEC, RETRY_SEC * (f.fails - 1))
        return [(h, _weight(pub, now)) for f in self._feeds.values()
                if now - f.ok_ts <= KEEP_SEC for h, pub in f.items]

    def _log(self, now: float) -> None:
        """Mot dong moi lan doc tin; WARNING khi danh sach nguon hong thay doi."""
        v, n = self._value, len(self._feeds)
        bad = [u for u, f in self._feeds.items() if f.err]
        used = sum(1 for f in self._feeds.values() if f.items and now - f.ok_ts <= KEEP_SEC)
        log.log(logging.WARNING if bad and bad != self._bad else logging.INFO,
                "TIN TUC: diem %+.4f tu %d tin cua %d/%d nguon, %d tin khan cap%s",
                v.score, v.n_articles, used, n, v.urgent_bearish,
                "".join(f" | hong: {u.split('//')[-1][:40]} ({self._feeds[u].err})" for u in bad))
        self._bad = bad

    def get(self, token: str = "") -> SentimentResult:
        now = time.time()
        if now - self._ts < self.ttl:
            return self._value
        # Tinh ca lan doc HONG: `_monitor` goi ham nay cho TUNG vi the, khong duoc cho lai moi lan.
        self._ts = now
        weighted = self._read(now)
        headlines = [h for h, _ in weighted] + fetch_cryptopanic(token)
        if not headlines:
            log.warning("TIN TUC: khong doc duoc nguon nao, giu diem cu %+.4f", self._value.score)
            return self._value
        llm = _llm_score(headlines)
        if llm is not None:
            score, urgent_n = llm, 0
        else:
            num = den = 0.0
            urgent_n = 0
            for h, w in weighted or [(h, 1.0) for h in headlines]:
                s, urg = score_text(h)
                num += s * w
                den += w
                urgent_n += 1 if urg else 0
            score = num / max(den, 1e-9)
        self._value = SentimentResult(score=round(max(-1.0, min(1.0, score)), 4),
            n_articles=len(headlines), headlines=headlines[:10], urgent_bearish=urgent_n,
            ts=max((f.ok_ts for f in self._feeds.values()), default=0.0))
        self._log(now)
        return self._value

    def inject(self, score: float, n: int = 5) -> SentimentResult:
        self._value = SentimentResult(score=score, n_articles=n, headlines=[])
        self._ts = time.time()
        return self._value
