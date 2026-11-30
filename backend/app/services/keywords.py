"""Milestone 3 — Keyword & hashtag validation pipeline (spec §23)."""
from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError, Conflict
from app.integrations import vidiq as vq
from app.integrations.youtube_data import YouTubeData
from app.models import WorkspaceSetting
from app.models_keywords import (
    KeywordCandidate,
    KeywordSearchAudit,
    KeywordSearchResult,
    KeywordSource,
    VidiqKeywordMetric,
)
from app.models_research import AudienceInsight, MarketBrief
from app.services import analytics as an
from app.services import research
from app.services.quota import QuotaBudgetExceeded, QuotaGuard
from app.services.scope import get_scoped, get_workspace
from app.services.system import ensure_not_paused

DEFAULT_THRESHOLD = 5.0
SAMPLE = 10
RANK_FORMULA = ("Tổng = liên quan YouTube (40) + nhu cầu tìm kiếm vidIQ (20) + cạnh tranh vidIQ thấp (10) "
                "+ bằng chứng outlier đối thủ (20) + khớp câu hỏi khán giả (10). Thành phần thiếu dữ liệu "
                "được bỏ qua và làm giảm độ phủ, không bị tính là 0.")


def _now() -> datetime:
    return datetime.now(UTC)


def fold(s: str) -> str:
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _setting(s: Session, ws_id: int, key: str, default=None):
    row = s.scalar(select(WorkspaceSetting).where(WorkspaceSetting.workspace_id == ws_id, WorkspaceSetting.key == key))
    return row.value if row else default


def threshold_for(s: Session, ws_id: int) -> float:
    try:
        return float(_setting(s, ws_id, "keyword_relevance_threshold", DEFAULT_THRESHOLD))
    except (TypeError, ValueError):
        return DEFAULT_THRESHOLD


# ------------------------------------------------------------------------------ candidates
def upsert_candidate(s: Session, ws_id: int, phrase: str, kind: str, source_type: str, ref: str,
                     detail: dict | None = None, evidence: dict | None = None) -> KeywordCandidate | None:
    norm = vq.normalize_keyword(phrase)
    if kind == "hashtag":
        norm = norm.replace(" ", "")
    if len(norm) < 2 or len(norm) > 120:
        return None
    c = s.scalar(select(KeywordCandidate).where(KeywordCandidate.workspace_id == ws_id, KeywordCandidate.kind == kind,
                                                KeywordCandidate.normalized == norm))
    if c is None:
        c = KeywordCandidate(workspace_id=ws_id, kind=kind, phrase=phrase.strip()[:200], normalized=norm,
                             variants=[phrase.strip()], evidence=evidence or {})
        s.add(c)
        s.flush()
    else:
        if phrase.strip() not in (c.variants or []):
            c.variants = (c.variants or []) + [phrase.strip()]
        if evidence and (not c.evidence or (evidence.get("median_ratio") or 0) > (c.evidence.get("median_ratio") or 0)):
            c.evidence = evidence
    if not s.scalar(select(KeywordSource.id).where(KeywordSource.candidate_id == c.id, KeywordSource.source_type == source_type,
                                                   KeywordSource.ref == ref[:200])):
        s.add(KeywordSource(workspace_id=ws_id, candidate_id=c.id, source_type=source_type, ref=ref[:200],
                            original=phrase[:400], detail=detail or {}))
    return c


def generate_candidates(s: Session, ws_id: int, max_terms: int = 25, max_hashtags: int = 15) -> dict:
    ws = get_workspace(s, ws_id)
    brief = s.scalar(select(MarketBrief).where(MarketBrief.workspace_id == ws_id).order_by(MarketBrief.id.desc()).limit(1))
    if brief is None:
        raise AppError("No market brief yet. Run competitor discovery and market analysis first.", code="no_brief")
    p = brief.payload
    ref = f"brief:{brief.id}"
    before = len(list(s.scalars(select(KeywordCandidate.id).where(KeywordCandidate.workspace_id == ws_id))))
    terms: dict[str, dict] = {}
    for t in p.get("top_terms", [])[:max_terms]:
        terms[t["term"]] = t
    for fmt in ("short_candidate", "long_form_candidate"):
        for o in p.get("opportunities", {}).get(fmt, []):
            terms.setdefault(o["term"], {**o["evidence"], "term": o["term"]})
    for seed in _setting(s, ws_id, "seed_topics", []) or []:
        upsert_candidate(s, ws_id, str(seed), "keyword", "manual", "seed_topic", {"note": "seed topic set by you"})
    for term, t in terms.items():
        if not an.is_keyword_worthy(term, ws.language):
            continue
        ev = {"median_ratio": t.get("median_ratio"), "channels": t.get("channels"), "videos": t.get("videos"),
              "outlier_videos": t.get("outlier_videos"), "brief_id": brief.id}
        upsert_candidate(s, ws_id, term, "keyword", "competitor_term", ref, {"score": t.get("score")}, ev)

    # hashtags + public tags on breakout (outlier) videos, repeated across >= 2 videos
    rows = research.corpus(s, ws_id)
    tag_vids: dict[str, list[dict]] = defaultdict(list)
    ptag_vids: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if not r["is_outlier"]:
            continue
        for h in r["hashtags"]:
            tag_vids[h].append(r)
        for tg in (r["tags"] or []):
            ptag_vids[vq.normalize_keyword(tg)].append(r)
    for h, rs in sorted(tag_vids.items(), key=lambda kv: -len(kv[1]))[:max_hashtags]:
        if len(rs) < 2:
            continue
        ev = {"median_ratio": an.statistics.median([r["ratio_vs_channel_median"] for r in rs]),
              "channels": len({r["channel_id"] for r in rs}), "videos": len(rs), "outlier_videos": len(rs)}
        c = upsert_candidate(s, ws_id, f"#{h}", "hashtag", "breakout_hashtag", ref,
                             {"videos": [r["video_id"] for r in rs[:5]]}, ev)
    for tg, rs in sorted(ptag_vids.items(), key=lambda kv: -len(kv[1]))[:max_hashtags]:
        if not an.is_keyword_worthy(tg, "en") or len(rs) < 2 or len({r["channel_id"] for r in rs}) < 2:
            continue
        ev = {"median_ratio": an.statistics.median([r["ratio_vs_channel_median"] for r in rs]),
              "channels": len({r["channel_id"] for r in rs}), "videos": len(rs), "outlier_videos": len(rs)}
        upsert_candidate(s, ws_id, tg, "keyword", "competitor_tag", ref, {"videos": [r["video_id"] for r in rs[:5]]}, ev)

    # audience questions: link existing candidates whose phrase appears in a real viewer question
    questions = list(s.scalars(select(AudienceInsight).where(AudienceInsight.workspace_id == ws_id,
                                                             AudienceInsight.brief_id == brief.id,
                                                             AudienceInsight.insight_type == "audience_question")))
    cands = list(s.scalars(select(KeywordCandidate).where(KeywordCandidate.workspace_id == ws_id, KeywordCandidate.kind == "keyword")))
    linked = 0
    for q in questions:
        qn = f" {vq.normalize_keyword(q.statement)} "
        for c in cands:
            if f" {c.normalized} " in qn:
                upsert_candidate(s, ws_id, c.phrase, "keyword", "audience_question", f"insight:{q.id}",
                                 {"question": q.statement[:300], "video_url": (q.evidence or [{}])[0].get("video_url")})
                linked += 1
    # pick up vidIQ rows imported earlier for any new candidates
    s.commit()
    _apply_saved_export(s, ws_id)
    after = len(list(s.scalars(select(KeywordCandidate.id).where(KeywordCandidate.workspace_id == ws_id))))
    return {"brief_id": brief.id, "created": after - before, "total": after, "audience_links": linked,
            "language": ws.language}


def add_manual(s: Session, ws_id: int, phrase: str) -> KeywordCandidate:
    get_workspace(s, ws_id)
    kind = "hashtag" if phrase.strip().startswith("#") else "keyword"
    c = upsert_candidate(s, ws_id, phrase, kind, "manual", "manual")
    if c is None:
        raise AppError("Keyword must be 2–120 characters", code="invalid_keyword")
    s.commit()
    _apply_saved_export(s, ws_id)
    return c


# ------------------------------------------------------------------------------ relevance
def _content_tokens(norm: str, lang: str) -> list[str]:
    toks = norm.split()
    if lang == "vi":
        return toks
    keep = [t for t in toks if t not in an.STOPWORDS]
    return keep or toks


def _has_phrase(hay: str, phrase: str) -> bool:
    return bool(phrase) and re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", hay) is not None


def classify_result(kind: str, normalized: str, title: str, description: str, lang: str) -> tuple[str, str]:
    """Deterministic rules_v1. Returns (classification, reason). Related never counts as same-topic."""
    if not (title or "").strip():
        return "uncertain", "Kết quả không có tiêu đề để so khớp"
    lang = (lang or "").split("-")[0].lower()
    t, d = vq.normalize_keyword(title), vq.normalize_keyword(description or "")
    raw = f"{title} {description or ''}".lower()
    if kind == "hashtag":
        tag = normalized
        if re.search(rf"#{re.escape(tag)}(?!\w)", raw):
            where = "tiêu đề" if re.search(rf"#{re.escape(tag)}(?!\w)", (title or "").lower()) else "mô tả"
            return "same_topic", f"Có hashtag #{tag} trong {where}"
        if tag in t.replace(" ", ""):
            return "same_topic", f"Tiêu đề chứa '{tag}' (viết liền)"
        if fold(tag) in fold(t).replace(" ", ""):
            return "same_topic", f"Tiêu đề chứa '{tag}' khi bỏ dấu và viết liền"
        if tag in d.replace(" ", "") or fold(tag) in fold(d).replace(" ", ""):
            return "related_topic", f"Mô tả nhắc tới '{tag}' nhưng tiêu đề thì không"
        return "not_relevant", f"Không thấy #{tag} trong tiêu đề hoặc mô tả"
    if _has_phrase(t, normalized):
        return "same_topic", f"Tiêu đề chứa đúng cụm '{normalized}'"
    toks = _content_tokens(normalized, lang)
    if lang != "vi" and len(toks) > 1 and all(_has_phrase(t, x) for x in toks):
        return "same_topic", f"Tiêu đề chứa đủ các từ: {', '.join(toks)}"
    if _has_phrase(fold(t), fold(normalized)):
        return "related_topic", "Tiêu đề khớp cụm từ khi bỏ dấu (có thể khác nghĩa)"
    if _has_phrase(d, normalized):
        return "related_topic", "Chỉ mô tả chứa cụm từ, tiêu đề thì không"
    hit = [x for x in toks if _has_phrase(t, x)] if lang != "vi" else []
    if lang == "vi" and len(toks) >= 2:
        hit = [" ".join(toks[i:i + 2]) for i in range(len(toks) - 1) if _has_phrase(t, " ".join(toks[i:i + 2]))]
    if hit and (lang != "vi" or len(hit) >= 1) and len(toks) > 1:
        return "related_topic", f"Tiêu đề chỉ khớp một phần: {', '.join(hit)}"
    return "not_relevant", f"Tiêu đề và mô tả không chứa '{normalized}'"


def run_audit(s: Session, src: YouTubeData, guard: QuotaGuard, c: KeywordCandidate, *, region: str, lang: str,
              threshold: float) -> KeywordSearchAudit:
    query = c.phrase if c.kind == "keyword" else f"#{c.normalized}"
    items = guard.call("search.list", lambda: src.search_videos(q=query, region_code=region, relevance_language=lang,
                                                                published_after=None, order="relevance", max_results=SAMPLE))
    vids = [i for i in items if i.get("id", {}).get("videoId")][:SAMPLE]  # videos only (no channels/playlists/ads)
    # search snippets truncate descriptions; fetch full title/description (1 unit for all 10) so hashtags are seen
    full: dict[str, dict] = {}
    if vids:
        try:
            for it in guard.call("videos.list", lambda: src.list_videos([v["id"]["videoId"] for v in vids])):
                full[it["id"]] = it.get("snippet", {})
        except QuotaBudgetExceeded:
            raise
        except Exception:  # noqa: BLE001 — fall back to search snippets
            full = {}
    audit = KeywordSearchAudit(workspace_id=c.workspace_id, candidate_id=c.id, query=query, region_code=region,
                               relevance_language=lang, threshold=threshold, is_mock=src.is_mock, executed_at=_now())
    s.add(audit)
    s.flush()
    counts = defaultdict(int)
    for rank, it in enumerate(vids, 1):
        sn = {**it.get("snippet", {}), **{k: v for k, v in full.get(it["id"]["videoId"], {}).items()
                                           if k in ("title", "description")}}
        cls, reason = classify_result(c.kind, c.normalized, sn.get("title", ""), sn.get("description", ""), lang)
        counts[cls] += 1
        s.add(KeywordSearchResult(workspace_id=c.workspace_id, audit_id=audit.id, rank=rank,
                                  youtube_video_id=it["id"]["videoId"],
                                  url=f"https://www.youtube.com/watch?v={it['id']['videoId']}",
                                  title=(sn.get("title") or "")[:300], channel_title=(sn.get("channelTitle") or "")[:300],
                                  published_at=an.parse_rfc3339(sn.get("publishedAt")), classification=cls, reason=reason))
    audit.results_inspected = len(vids)
    audit.quota_cost = 100 + (1 if vids else 0)
    audit.same_topic, audit.related_topic = counts["same_topic"], counts["related_topic"]
    audit.not_relevant, audit.uncertain = counts["not_relevant"], counts["uncertain"]
    audit.score = round(audit.same_topic / SAMPLE * 10, 2)   # the user's formula: same_topic_count / 10 * 10
    audit.passed = audit.score > threshold
    audit.provisional = audit.results_inspected < SAMPLE
    c.latest_audit_id = audit.id
    c.status = "provisional" if audit.provisional else ("passed" if audit.passed else "failed")
    s.commit()
    return audit


def validate(s: Session, src: YouTubeData, ws_id: int, candidate_ids: list[int] | None, limit: int,
             threshold: float | None = None, include_audited: bool = False) -> dict:
    ensure_not_paused(s)
    ws = get_workspace(s, ws_id)
    thr = threshold if threshold is not None else threshold_for(s, ws_id)
    if candidate_ids:
        cands = [get_scoped(s, KeywordCandidate, i, ws_id) for i in candidate_ids]
    else:
        q = select(KeywordCandidate).where(KeywordCandidate.workspace_id == ws_id, KeywordCandidate.status != "archived")
        if not include_audited:
            q = q.where(KeywordCandidate.latest_audit_id.is_(None))
        cands = sorted(s.scalars(q), key=lambda c: -(_evidence_points(c) or 0) - (10 if _has_audience(c) else 0))
    cands = [c for c in cands if c.status != "archived"][:limit]
    if not cands:
        raise Conflict("No keyword candidates to validate", code="nothing_to_validate")
    guard = QuotaGuard(s, ws_id, is_mock=src.is_mock)
    done, error = [], None
    for c in cands:
        try:
            done.append(run_audit(s, src, guard, c, region=ws.market_country, lang=ws.language.split("-")[0], threshold=thr))
        except QuotaBudgetExceeded as e:
            error = e.message
            break
    return {"audited": len(done), "requested": len(cands), "quota_units_used": guard.units_used, "threshold": thr,
            "passed": sum(1 for a in done if a.passed and not a.provisional),
            "provisional": sum(1 for a in done if a.provisional), "error": error,
            "audit_ids": [a.id for a in done]}


# ------------------------------------------------------------------------------ vidIQ
def _store_metric(s: Session, c: KeywordCandidate, prov_name: str, res: vq.VidiqResult, is_mock: bool) -> VidiqKeywordMetric:
    m = VidiqKeywordMetric(workspace_id=c.workspace_id, candidate_id=c.id, source=prov_name, status=res.status,
                           geography=res.geography, metrics=res.metrics, unavailable_fields=res.unavailable_fields,
                           definitions={k: vq.DEFINITIONS[k] for k in res.metrics if k in vq.DEFINITIONS},
                           note=res.note, is_mock=is_mock, retrieved_at=_now())
    s.add(m)
    return m


def vidiq_rescore(s: Session, ws_id: int, cand_id: int, provider: vq.VidiqProvider | None) -> VidiqKeywordMetric:
    c = get_scoped(s, KeywordCandidate, cand_id, ws_id)
    ws = get_workspace(s, ws_id)
    audit = s.get(KeywordSearchAudit, c.latest_audit_id) if c.latest_audit_id else None
    if audit is None or not audit.passed:
        raise Conflict("vidIQ re-scoring is only for candidates that passed the YouTube relevance test",
                       code="relevance_not_passed")
    if provider is None:
        provider = _export_provider(s, ws_id)
    if provider is None:
        res = vq.VidiqResult("unavailable", unavailable_fields=vq.KNOWN_FIELDS, geography=ws.market_country,
                             note="vidIQ not connected: no official API configured and no export imported")
        m = _store_metric(s, c, "none", res, False)
    else:
        m = _store_metric(s, c, provider.name, provider.lookup(c.phrase if c.kind == "keyword" else c.normalized,
                                                                ws.market_country), provider.is_mock)
    s.commit()
    return m


def _export_provider(s: Session, ws_id: int) -> vq.ExportVidiq | None:
    saved = _setting(s, ws_id, "vidiq_export")
    if not saved or not saved.get("rows"):
        return None
    return vq.ExportVidiq(rows=saved["rows"], geography=saved.get("geography"))


def import_vidiq_export(s: Session, ws_id: int, text: str, geography: str | None) -> dict:
    get_workspace(s, ws_id)
    try:
        rows = vq.parse_export(text)
    except ValueError as e:
        raise AppError(str(e), code="invalid_vidiq_export") from None
    row = s.scalar(select(WorkspaceSetting).where(WorkspaceSetting.workspace_id == ws_id, WorkspaceSetting.key == "vidiq_export"))
    val = {"rows": rows, "geography": geography, "imported_at": _now().isoformat()}
    if row:
        row.value = val
    else:
        s.add(WorkspaceSetting(workspace_id=ws_id, key="vidiq_export", value=val))
    s.commit()
    matched = _apply_saved_export(s, ws_id)
    fields = sorted({k for r in rows.values() for k in r})
    return {"rows": len(rows), "fields_present": fields,
            "fields_missing": [f for f in vq.KNOWN_FIELDS if f not in fields], "matched_candidates": matched}


def _apply_saved_export(s: Session, ws_id: int) -> int:
    prov = _export_provider(s, ws_id)
    if prov is None:
        return 0
    n = 0
    for c in s.scalars(select(KeywordCandidate).where(KeywordCandidate.workspace_id == ws_id)):
        res = prov.lookup(c.phrase if c.kind == "keyword" else c.normalized, None)
        if res.status == "ok":
            latest = _latest_metric(s, c.id)
            if latest is None or latest.metrics != res.metrics:
                _store_metric(s, c, prov.name, res, False)
            n += 1
    s.commit()
    return n


def _latest_metric(s: Session, cand_id: int) -> VidiqKeywordMetric | None:
    return s.scalar(select(VidiqKeywordMetric).where(VidiqKeywordMetric.candidate_id == cand_id)
                    .order_by(VidiqKeywordMetric.id.desc()).limit(1))


# ------------------------------------------------------------------------------ ranking / output
def _evidence_points(c: KeywordCandidate) -> float | None:
    r = (c.evidence or {}).get("median_ratio")
    if r is None:
        return None
    return round(min(max(r - 1, 0) / 4, 1) * 20, 1)


def _has_audience(c: KeywordCandidate) -> bool:
    return any(src.source_type == "audience_question" for src in c.sources)


def rank(c: KeywordCandidate, audit: KeywordSearchAudit | None, metric: VidiqKeywordMetric | None) -> dict:
    comps: dict[str, Any] = {}
    maxes = {"youtube_relevance": 40, "vidiq_demand": 20, "vidiq_low_competition": 10, "competitor_outliers": 20,
             "audience_fit": 10}
    comps["youtube_relevance"] = round(audit.score / 10 * 40, 1) if audit else None
    vm = metric.metrics if metric and metric.status == "ok" else {}
    v = vm.get("search_volume")
    comps["vidiq_demand"] = round(min(math.log10(v + 1) / 5, 1) * 20, 1) if isinstance(v, (int, float)) else None
    comp = vm.get("competition")
    comps["vidiq_low_competition"] = round((1 - min(comp, 100) / 100) * 10, 1) if isinstance(comp, (int, float)) else None
    comps["competitor_outliers"] = _evidence_points(c)
    comps["audience_fit"] = 10.0 if _has_audience(c) else 0.0
    avail = {k: x for k, x in comps.items() if x is not None}
    cover = sum(maxes[k] for k in avail)
    total = round(sum(avail.values()), 1)
    conf = "high" if cover >= 90 and audit and not audit.provisional else ("medium" if cover >= 60 else "low")
    return {"total": total, "max_available": cover, "coverage_pct": cover, "confidence": conf,
            "components": comps, "component_max": maxes}


def candidate_out(s: Session, c: KeywordCandidate) -> dict:
    audit = s.get(KeywordSearchAudit, c.latest_audit_id) if c.latest_audit_id else None
    metric = _latest_metric(s, c.id)
    n_audits = len(list(s.scalars(select(KeywordSearchAudit.id).where(KeywordSearchAudit.candidate_id == c.id))))
    return {
        "id": c.id, "workspace_id": c.workspace_id, "kind": c.kind, "phrase": c.phrase, "normalized": c.normalized,
        "variants": c.variants, "status": c.status, "evidence": c.evidence,
        "sources": [{"type": x.source_type, "ref": x.ref, "original": x.original, "detail": x.detail} for x in c.sources],
        "youtube_relevance": None if audit is None else {
            "audit_id": audit.id, "score": audit.score, "same_topic": audit.same_topic, "related_topic": audit.related_topic,
            "not_relevant": audit.not_relevant, "uncertain": audit.uncertain, "inspected": audit.results_inspected,
            "passed": audit.passed, "provisional": audit.provisional, "threshold": audit.threshold,
            "executed_at": audit.executed_at.isoformat(), "is_mock": audit.is_mock, "audits_total": n_audits},
        "vidiq": None if metric is None else {
            "source": metric.source, "status": metric.status, "metrics": metric.metrics,
            "unavailable_fields": metric.unavailable_fields, "definitions": metric.definitions,
            "geography": metric.geography, "note": metric.note, "retrieved_at": metric.retrieved_at.isoformat(),
            "is_mock": metric.is_mock},
        "ranking": rank(c, audit, metric),
    }


def audit_out(a: KeywordSearchAudit) -> dict:
    return {"id": a.id, "candidate_id": a.candidate_id, "query": a.query, "region_code": a.region_code,
            "relevance_language": a.relevance_language, "search_mode": a.search_mode, "personalized": a.personalized,
            "note": ("Tìm qua API chính thức, không đăng nhập/không cá nhân hoá. Kết quả vẫn có thể thay đổi theo vùng, "
                     "ngôn ngữ, thời điểm và thử nghiệm xếp hạng của YouTube; không phải là kết quả 'trung lập tuyệt đối'."),
            "inspected": a.results_inspected, "same_topic": a.same_topic, "related_topic": a.related_topic,
            "not_relevant": a.not_relevant, "uncertain": a.uncertain, "score": a.score, "threshold": a.threshold,
            "passed": a.passed, "provisional": a.provisional, "classifier": a.classifier, "quota_cost": a.quota_cost,
            "is_mock": a.is_mock, "executed_at": a.executed_at.isoformat(),
            "formula": "điểm = số kết quả cùng chủ đề / 10 × 10; đạt khi điểm > ngưỡng; < 10 kết quả = tạm tính",
            "results": [{"rank": r.rank, "video_id": r.youtube_video_id, "url": r.url, "title": r.title,
                         "channel_title": r.channel_title, "published_at": r.published_at.isoformat() if r.published_at else None,
                         "classification": r.classification, "reason": r.reason} for r in a.results]}
