"""vidIQ adapter (spec §23.3). Only authorized access paths:

1. User export: the user exports keyword data from their own vidIQ account (CSV) and imports it.
   We read only the columns that exist; nothing is guessed.
2. Mock: deterministic provider for tests/demos, flagged is_mock everywhere.
3. Direct API: not implemented — no documented public vidIQ API is configured/verified for this app.
   It reports `not_connected` instead of scraping the vidIQ UI.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Protocol

from app.services.analytics import normalize_text

DEFINITIONS = {
    "search_volume": "vidIQ estimated monthly searches (estimate, not guaranteed traffic)",
    "competition": "vidIQ competition score (higher = harder)",
    "overall_score": "vidIQ overall keyword score (vidIQ's own blend of volume and competition)",
    "trend": "vidIQ trend signal as exported",
    "related_keywords": "related keywords returned by vidIQ",
}
KNOWN_FIELDS = list(DEFINITIONS)

# header aliases seen in exports (lower-cased, punctuation stripped)
_ALIASES = {
    "keyword": "keyword", "keywords": "keyword", "term": "keyword", "tu khoa": "keyword",
    "search volume": "search_volume", "volume": "search_volume", "estimated search volume": "search_volume",
    "monthly searches": "search_volume", "est monthly searches": "search_volume",
    "competition": "competition", "competition score": "competition",
    "overall": "overall_score", "overall score": "overall_score", "keyword score": "overall_score", "score": "overall_score",
    "trend": "trend", "trending": "trend",
    "related": "related_keywords", "related keywords": "related_keywords",
}


@dataclass
class VidiqResult:
    status: str                      # ok | not_found | unavailable
    metrics: dict = field(default_factory=dict)
    unavailable_fields: list[str] = field(default_factory=list)
    geography: str | None = None
    note: str | None = None


class VidiqProvider(Protocol):
    name: str
    is_mock: bool

    def lookup(self, keyword: str, region: str | None) -> VidiqResult: ...


def _num(v: str | None):
    if v is None:
        return None
    s = str(v).strip().replace(",", "").replace(" ", "")
    if not s or s in {"-", "—", "n/a", "N/A"}:
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([kKmM]?)", s)
    if not m:
        return None
    n = float(m.group(1)) * {"": 1, "k": 1e3, "K": 1e3, "m": 1e6, "M": 1e6}[m.group(2)]
    return int(n) if n.is_integer() else round(n, 2)


def parse_export(text: str) -> dict[str, dict]:
    """CSV/TSV text -> {normalized keyword: {field: value}} with only present, parseable fields."""
    sample = text[:2000]
    delim = "\t" if sample.count("\t") > sample.count(",") else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    if not rows:
        return {}
    header = [_ALIASES.get(re.sub(r"[^\w ]", "", h).strip().lower()) for h in rows[0]]
    if "keyword" not in header:
        raise ValueError("Export has no 'keyword' column")
    out: dict[str, dict] = {}
    for r in rows[1:]:
        rec: dict = {}
        for h, v in zip(header, r):
            if not h or v is None or str(v).strip() == "":
                continue
            if h == "keyword":
                rec["keyword"] = v.strip()
            elif h in ("search_volume", "competition", "overall_score"):
                n = _num(v)
                if n is not None:
                    rec[h] = n
            elif h == "related_keywords":
                rec[h] = [x.strip() for x in re.split(r"[;|]", v) if x.strip()]
            else:
                rec[h] = v.strip()
        if rec.get("keyword"):
            out[normalize_keyword(rec.pop("keyword"))] = rec
    return out


def normalize_keyword(s: str) -> str:
    s = normalize_text(s).lstrip("#")
    s = re.sub(r"[^\w\s'-]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


@dataclass
class ExportVidiq:
    """Lookups against keyword rows the user imported from their own vidIQ export."""

    rows: dict[str, dict]
    geography: str | None = None
    name: str = "vidiq_export"
    is_mock: bool = False

    def lookup(self, keyword, region):
        rec = self.rows.get(normalize_keyword(keyword))
        if rec is None:
            return VidiqResult("not_found", note="Keyword not present in the imported vidIQ export",
                               unavailable_fields=KNOWN_FIELDS, geography=self.geography)
        metrics = {k: v for k, v in rec.items() if k in KNOWN_FIELDS}
        return VidiqResult("ok", metrics, [f for f in KNOWN_FIELDS if f not in metrics], self.geography)


@dataclass
class MockVidiq:
    """Returns volume + competition for some keywords; NEVER returns overall_score/trend, so tests can
    verify that unsupported metrics stay unavailable instead of being fabricated."""

    name: str = "mock"
    is_mock: bool = True

    def lookup(self, keyword, region):
        n = normalize_keyword(keyword)
        h = sum(map(ord, n))
        if h % 5 == 0:
            return VidiqResult("not_found", unavailable_fields=KNOWN_FIELDS, geography=region, note="mock: no data")
        metrics = {"search_volume": (h * 37) % 50_000 + 100, "competition": h % 100}
        return VidiqResult("ok", metrics, [f for f in KNOWN_FIELDS if f not in metrics], region)


def api_status(has_key: bool) -> dict:
    return {
        "direct_api": "not_connected",
        "direct_api_note": ("Chưa có API vidIQ chính thức nào được cấu hình và xác minh cho app này, nên app không tự "
                            "đăng nhập hay đọc giao diện vidIQ."
                            + (" Có VIDIQ_API_KEY nhưng chưa dùng cho đến khi xác minh được API chính thức." if has_key else "")),
        "export_import": "available",
    }
