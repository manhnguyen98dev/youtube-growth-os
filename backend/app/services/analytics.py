"""Pure, deterministic analytics used by Milestone 2. No I/O, fully unit-tested.

Every function returns explicit "unknown / insufficient" markers instead of guessing
(spec §3: channel age, Shorts vs long-form, growth).
"""
from __future__ import annotations

import math
import re
import statistics
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

NEW_CHANNEL_MAX_DAYS = 90
SHORT_MAX_SECONDS = 180  # current upper bound for Shorts; duration alone is NOT proof

# --------------------------------------------------------------------------- durations
_ISO_DUR = re.compile(
    r"^P(?:(?P<w>\d+)W)?(?:(?P<d>\d+)D)?(?:T(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+(?:\.\d+)?)S)?)?$"
)


def parse_iso8601_duration(value: str | None) -> int | None:
    """'PT1H2M3S' -> 3723. Returns None for missing/invalid values (e.g. live 'P0D' -> 0)."""
    if not value or not isinstance(value, str):
        return None
    m = _ISO_DUR.match(value.strip())
    if not m or value.strip() in ("P", "PT"):
        return None
    g = {k: float(v) if v else 0.0 for k, v in m.groupdict().items()}
    total = g["w"] * 604800 + g["d"] * 86400 + g["h"] * 3600 + g["m"] * 60 + g["s"]
    return int(round(total))


# --------------------------------------------------------------------------- channel age
@dataclass(frozen=True)
class ChannelAge:
    days: int | None
    is_new: bool | None  # None = unknown (never silently qualified)
    status: str          # known | unknown


def channel_age(published_at: datetime | None, now: datetime | None = None) -> ChannelAge:
    if published_at is None or published_at.tzinfo is None:
        return ChannelAge(None, None, "unknown")
    now = now or datetime.now(UTC)
    delta = now.astimezone(UTC) - published_at.astimezone(UTC)
    if delta.total_seconds() < 0:
        return ChannelAge(None, None, "unknown")
    days = delta.days
    return ChannelAge(days, days <= NEW_CHANNEL_MAX_DAYS, "known")


def parse_rfc3339(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else None


# --------------------------------------------------------------------------- format
@dataclass(frozen=True)
class FormatGuess:
    candidate: str   # short_candidate | long_form_candidate | unknown
    confidence: str  # low | medium | high
    reason: str


_SHORTS_TAG = re.compile(r"#shorts?\b", re.IGNORECASE)


def classify_format(duration_seconds: int | None, title: str = "", description: str = "",
                    live_broadcast_content: str | None = None) -> FormatGuess:
    if live_broadcast_content in ("live", "upcoming"):
        return FormatGuess("unknown", "low", f"live_broadcast_content={live_broadcast_content}")
    if duration_seconds is None or duration_seconds <= 0:
        return FormatGuess("unknown", "low", "duration unavailable")
    tagged = bool(_SHORTS_TAG.search(title or "") or _SHORTS_TAG.search(description or ""))
    if duration_seconds > SHORT_MAX_SECONDS:
        return FormatGuess("long_form_candidate", "high", f"duration {duration_seconds}s > {SHORT_MAX_SECONDS}s")
    if tagged:
        return FormatGuess("short_candidate", "medium",
                           f"duration {duration_seconds}s <= {SHORT_MAX_SECONDS}s and #shorts in title/description")
    if duration_seconds <= 60:
        return FormatGuess("short_candidate", "low", f"duration {duration_seconds}s <= 60s; no #shorts signal")
    return FormatGuess("unknown", "low",
                       f"duration {duration_seconds}s is in the 61–{SHORT_MAX_SECONDS}s overlap; no #shorts signal")


# --------------------------------------------------------------------------- growth
GROWTH_WINDOWS = {"24h": timedelta(hours=24), "48h": timedelta(hours=48), "7d": timedelta(days=7), "30d": timedelta(days=30)}


def growth_windows(snapshots: Sequence[tuple[datetime, int | None]], now: datetime | None = None,
                   tolerance: float = 0.5) -> dict[str, dict]:
    """snapshots: (captured_at, value) in any order. For each window we need a latest point and
    a baseline point at least `window*(1-tolerance)` older. Otherwise: insufficient_history."""
    pts = sorted([(t, v) for t, v in snapshots if v is not None], key=lambda p: p[0])
    out: dict[str, dict] = {}
    if len(pts) < 2:
        for k in GROWTH_WINDOWS:
            out[k] = {"status": "insufficient_history", "observations": len(pts)}
        return out
    latest_t, latest_v = pts[-1]
    for name, win in GROWTH_WINDOWS.items():
        target = latest_t - win
        min_span = win * (1 - tolerance)
        # baseline = the observation closest to target that is at least min_span older than latest
        cands = [(t, v) for t, v in pts[:-1] if latest_t - t >= min_span]
        if not cands:
            out[name] = {"status": "insufficient_history", "observations": len(pts)}
            continue
        bt, bv = min(cands, key=lambda p: abs((p[0] - target).total_seconds()))
        hours = (latest_t - bt).total_seconds() / 3600
        gained = latest_v - bv
        out[name] = {
            "status": "ok",
            "gained": gained,
            "per_day": round(gained / hours * 24, 2) if hours > 0 else None,
            "pct": round(gained / bv * 100, 2) if bv else None,
            "observed_hours": round(hours, 1),
            "from": bt.isoformat(), "to": latest_t.isoformat(),
        }
    return out


def acceleration(snapshots: Sequence[tuple[datetime, int | None]]) -> dict:
    """Velocity of the most recent interval vs the previous one; needs >= 3 observations."""
    pts = sorted([(t, v) for t, v in snapshots if v is not None], key=lambda p: p[0])
    if len(pts) < 3:
        return {"status": "insufficient_history", "observations": len(pts)}
    (t0, v0), (t1, v1), (t2, v2) = pts[-3:]
    h1, h2 = (t1 - t0).total_seconds() / 3600, (t2 - t1).total_seconds() / 3600
    if h1 <= 0 or h2 <= 0:
        return {"status": "insufficient_history", "observations": len(pts)}
    prev, recent = (v1 - v0) / h1 * 24, (v2 - v1) / h2 * 24
    return {"status": "ok", "previous_per_day": round(prev, 2), "recent_per_day": round(recent, 2),
            "ratio": round(recent / prev, 2) if prev > 0 else None}


# --------------------------------------------------------------------------- outliers
def views_per_day(views: int | None, published_at: datetime | None, now: datetime | None = None) -> float | None:
    if views is None or published_at is None:
        return None
    now = now or datetime.now(UTC)
    days = max((now - published_at).total_seconds() / 86400, 1.0)  # floor at 1 day: avoids huge ratios for brand-new uploads
    return views / days


@dataclass
class VideoPerf:
    key: str
    channel_key: str
    format: str
    views: int | None
    published_at: datetime | None
    subscribers: int | None = None


def outlier_metrics(videos: Sequence[VideoPerf], now: datetime | None = None, min_baseline: int = 5) -> dict[str, dict]:
    """Per video: views/day, ratio vs the channel's own median views/day **within the same format**,
    and views/subscriber. Baseline needs >= `min_baseline` other videos of that format."""
    now = now or datetime.now(UTC)
    vpd = {v.key: views_per_day(v.views, v.published_at, now) for v in videos}
    groups: dict[tuple[str, str], list[VideoPerf]] = {}
    for v in videos:
        groups.setdefault((v.channel_key, v.format), []).append(v)
    out: dict[str, dict] = {}
    for v in videos:
        peers = [vpd[p.key] for p in groups[(v.channel_key, v.format)] if p.key != v.key and vpd[p.key] is not None]
        res: dict = {"views_per_day": round(vpd[v.key], 2) if vpd[v.key] is not None else None,
                     "baseline_n": len(peers), "format": v.format}
        if vpd[v.key] is not None and len(peers) >= min_baseline:
            med = statistics.median(peers)
            res["channel_median_views_per_day"] = round(med, 2)
            res["ratio_vs_channel_median"] = round(vpd[v.key] / med, 2) if med > 0 else None
            res["confidence"] = "medium" if len(peers) >= 10 else "low"
        else:
            res["ratio_vs_channel_median"] = None
            res["confidence"] = "insufficient_baseline"
        if v.subscribers and v.views is not None:
            res["views_per_subscriber"] = round(v.views / v.subscribers, 3)
        else:
            res["views_per_subscriber"] = None
        ratio = res["ratio_vs_channel_median"]
        res["is_outlier"] = bool(ratio is not None and ratio >= 3.0)
        out[v.key] = res
    return out


OUTLIER_FORMULA = ("Tỷ lệ so với trung vị kênh = (view / số ngày từ khi đăng, tối thiểu 1) ÷ trung vị view/ngày của các video "
                   "khác cùng kênh, cùng định dạng; là outlier khi tỷ lệ ≥ 3 và có ≥ 5 video để so sánh")


# --------------------------------------------------------------------------- title patterns
TITLE_TEMPLATES: list[tuple[str, re.Pattern]] = [
    ("comparison", re.compile(r"\b(vs\.?|versus|so với|hay là|or)\b", re.I)),
    ("how_to", re.compile(r"\b(how to|cách|hướng dẫn|làm sao để|tutorial)\b", re.I)),
    ("how_it_works", re.compile(r"\b(how (does|do|did)|why (does|do|did|is|are)|tại sao|vì sao|như thế nào|explained|giải thích)\b", re.I)),
    ("list", re.compile(r"^\s*(top\s*)?\d{1,3}\s+\w+|\b(top|những)\s+\d{1,3}\b", re.I)),
    ("question", re.compile(r"\?\s*$|^(what|who|where|when|which|is|are|can|could|should|would|did|do)\b|\b(là gì|có thật)\b", re.I)),
    ("case_study", re.compile(r"\b(case study|story of|câu chuyện|the rise and fall|inside)\b", re.I)),
    ("curiosity_gap", re.compile(r"(\.\.\.|…|you won'?t believe|nobody|no one|secret|bí mật|sự thật|truth|shocking|bất ngờ)", re.I)),
    ("promise", re.compile(r"\b(in \d+ (minutes|seconds|days)|easy|simple|fast|nhanh|đơn giản|dễ)\b", re.I)),
]


def classify_title(title: str) -> str:
    for name, rx in TITLE_TEMPLATES:
        if rx.search(title or ""):
            return name
    return "statement"


_HASHTAG = re.compile(r"(?<![\w&])#([^\s#.,!?;:()\[\]{}\"'/\\]{2,60})", re.UNICODE)


def extract_hashtags(*texts: str) -> list[str]:
    seen: dict[str, None] = {}
    for t in texts:
        for m in _HASHTAG.finditer(t or ""):
            tag = m.group(1).lower()
            if not tag.isdigit():
                seen.setdefault(tag, None)
    return list(seen)


STOPWORDS = set("""
a an the and or but if of to in on at by for with from as is are was were be been being it its this that these those
i you he she we they me my your our their his her them us not no yes so do does did have has had will would can could
should just than then there here what which who whom when where why how all any each more most other some such only own
same too very s t don now new video videos official full part ep episode shorts short youtube channel subscribe
và của là có cho với những các một này đó khi thì mà được trong ra vào lại cũng như để không đã sẽ đang rất nhiều
người về từ theo nếu bạn mình ta tôi chúng họ nó gì sao nào hay hoặc thế nhé nha ạ đi lên xuống
""".split())

_TOKEN = re.compile(r"[^\W\d_][\w'’-]*", re.UNICODE)


def normalize_text(s: str) -> str:
    return unicodedata.normalize("NFC", s or "").lower()


VI_STOP_SYLLABLES = set("""
tại điều đến những sự khi nếu vậy rồi cả hơn nhất bị tự ở thể cái chỉ này kia đây ấy thật lắm quá luôn mới
cùng nhau giữa trên dưới sau trước ngoài trong về theo bởi vì nên do qua lúc đang sẽ đã vẫn còn chưa nữa hết
mọi mỗi các những từng sao gì nào ai đâu bao giờ thế này có không là của và với cho một hai ba phần tập
""".split())
EN_EXTRA_STOP = set("go get got make made like ever really actually one two three many much also way thing things back".split())


def _tokens(title: str) -> list[str]:
    toks = [t.strip("'’-") for t in _TOKEN.findall(normalize_text(_HASHTAG.sub(" ", title or "")))]
    return [t for t in toks if t]


def title_terms(title: str, lang: str | None = None) -> list[str]:
    """Candidate terms for pattern mining.
    - Vietnamese is written in syllables, so single syllables ("vũ", "trụ") are meaningless: we use
      2- and 3-syllable n-grams whose edges are not function syllables.
    - Other languages: unigrams + bigrams without stopwords."""
    toks = _tokens(title)
    seen: dict[str, None] = {}
    if (lang or "").split("-")[0].lower() == "vi":
        stop = STOPWORDS | VI_STOP_SYLLABLES
        for n in (2, 3):
            for i in range(len(toks) - n + 1):
                g = toks[i:i + n]
                if g[0] in stop or g[-1] in stop or any(len(x) == 1 for x in g):
                    continue
                seen.setdefault(" ".join(g), None)
        return list(seen)
    stop = STOPWORDS | EN_EXTRA_STOP
    uni = [t for t in toks if t not in stop and len(t) > 1]
    bi = [f"{a} {b}" for a, b in zip(toks, toks[1:]) if a not in stop and b not in stop]
    for t in uni + bi:
        seen.setdefault(t, None)
    return list(seen)


def match_tokens(text: str) -> set[str]:
    """Tokens for topic matching (seed topic vs. titles): all non-stopword tokens, any language."""
    return {t for t in _tokens(text) if t not in STOPWORDS and len(t) > 1}


@dataclass
class TermStat:
    term: str
    videos: int
    channels: int
    outlier_videos: int
    median_ratio: float | None
    score: float
    examples: list[str]


def rank_terms(items: Iterable[tuple[str, str, list[str], float | None]], min_channels: int = 2,
               limit: int = 40, min_videos: int = 1) -> list[TermStat]:
    """items: (video_key, channel_key, terms, ratio_vs_channel_median or None).
    Score rewards association with outperforming videos across *distinct* channels, so a frequent
    term used only by weak videos ranks below a rarer term shared by several outliers (spec §22.4)."""
    acc: dict[str, dict] = {}
    for vkey, ckey, terms, ratio in items:
        for t in terms:
            a = acc.setdefault(t, {"videos": [], "channels": set(), "ratios": []})
            a["videos"].append(vkey)
            a["channels"].add(ckey)
            if ratio is not None:
                a["ratios"].append(ratio)
    out: list[TermStat] = []
    for t, a in acc.items():
        if len(a["channels"]) < min_channels or len(a["videos"]) < min_videos:
            continue
        ratios = a["ratios"]
        med = statistics.median(ratios) if ratios else None
        outl = sum(1 for r in ratios if r >= 3.0)
        # performance lift (log of median ratio, 0 when unknown/<=1), breadth across channels, outlier count
        lift = math.log2(med) if med and med > 1 else 0.0
        score = round((1 + lift) * math.log2(1 + len(a["channels"])) * (1 + outl) * (0.5 if med is not None and med < 1 else 1.0), 3)
        out.append(TermStat(t, len(a["videos"]), len(a["channels"]), outl,
                            round(med, 2) if med is not None else None, score, a["videos"][:5]))
    out.sort(key=lambda s: (-s.score, -s.channels, s.term))
    # drop a term when a longer term containing it covers exactly the same videos ("biến" vs "biến mất")
    sets = {t: set(acc[t]["videos"]) for t in (x.term for x in out)}
    keep = []
    for ts in out:
        words = ts.term.split()
        if any(o.term != ts.term and len(o.term.split()) > len(words) and all(w in o.term.split() for w in words)
               and sets[o.term] == sets[ts.term] for o in out):
            continue
        keep.append(ts)
    return keep[:limit]


# --------------------------------------------------------------------------- market structure
def herfindahl(shares: Sequence[float]) -> float | None:
    tot = sum(shares)
    if tot <= 0:
        return None
    return round(sum((s / tot) ** 2 for s in shares), 4)


def concentration_label(hhi: float | None) -> str:
    if hhi is None:
        return "unknown"
    if hhi >= 0.25:
        return "concentrated"
    if hhi >= 0.15:
        return "moderately_concentrated"
    return "fragmented"


def upload_cadence(published: Sequence[datetime], now: datetime | None = None, window_days: int = 90) -> dict:
    now = now or datetime.now(UTC)
    recent = [p for p in published if p and (now - p).days <= window_days]
    return {"uploads_last_90d": len(recent), "per_week": round(len(recent) / (window_days / 7), 2),
            "last_upload_days_ago": min(((now - p).days for p in published if p), default=None)}


_VI_CHARS = re.compile(r"[ăâđêôơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]", re.I)


def guess_language(texts: Sequence[str]) -> str | None:
    """Very small heuristic used only as a fallback when the API exposes no language field."""
    joined = " ".join(texts)[:5000]
    if not joined.strip():
        return None
    if len(_VI_CHARS.findall(joined)) >= 5:
        return "vi"
    if re.search(r"[぀-ヿ]", joined):
        return "ja"
    if re.search(r"[가-힯]", joined):
        return "ko"
    ascii_ratio = sum(c.isascii() for c in joined) / len(joined)
    return "en" if ascii_ratio > 0.97 else None


QUESTION_RX = {
    "en": re.compile(r"\w\s*\?|^(how|why|what|where|when|which|who|can you|could you|is there|are there|does|do you)\b", re.I),
    "vi": re.compile(r"\w\s*\?|\b(làm sao|làm thế nào|tại sao|vì sao|là gì|có phải|ở đâu|như thế nào|bao nhiêu|cho (mình|tui|tôi|em) hỏi|ai biết)\b", re.I),
}


def is_audience_question(text: str, lang: str | None = None) -> bool:
    t = (text or "").strip()
    if not 12 <= len(t) <= 400:
        return False
    l2 = (lang or "").split("-")[0].lower()
    rxs = [QUESTION_RX[l2]] if l2 in QUESTION_RX else list(QUESTION_RX.values())
    return any(rx.search(t) for rx in rxs)


# Words/phrases that are too generic to be a searchable topic keyword on their own (Keyword Lab only).
GENERIC_EN = set("""over about after before into out side hour hours minute minutes year years time times day days week
best great greatest top first last ever never people world thing things life big little real true story stories teach
while go going full new old most every something everything nothing someone why what how just like
help feel smart comfy facts fact built power terrifying amazing incredible explained""".split())
GENERIC_VI = {"mãi mãi", "thành công", "thực sự", "bất ngờ", "xảy ra", "hàng tỷ", "tỷ lần", "không thể", "có thể",
              "như thế", "điều gì", "tại sao", "kinh ngạc", "đáng sợ", "sự thật", "lần đầu", "đầu tiên", "cuối cùng",
              "thế giới", "con người", "bây giờ", "mọi người", "thực tế", "hoàn toàn", "khám phá", "giải mã", "cực gắt", "cực kỳ", "siêu hay", "giải thích", "kiến thức",
              "hình thành", "xây dựng", "dễ hiểu", "bí ẩn"}


def is_keyword_worthy(term: str, lang: str | None) -> bool:
    l2 = (lang or "").split("-")[0].lower()
    words = term.split()
    if l2 == "vi":
        return len(words) == 2 and term not in GENERIC_VI
    if len(words) == 1:
        return len(term) >= 4 and term not in GENERIC_EN and term not in STOPWORDS
    return not all(w in GENERIC_EN or w in STOPWORDS for w in words)
