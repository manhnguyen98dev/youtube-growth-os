"""Milestone 5 — Content planner and production pipeline (spec §25.2, §25.3, §26.2).

Design rules:
* 16 stages, each with an explicit status. A stage is `done` only when its artifact exists (file with sha256,
  script without placeholders, sources present, QA report, package version…).
* Tools without a supported API (voice providers that are not connected, Google Flow / image tools, music
  libraries) become human task cards with exact prompts → `waiting_for_manual_action`. Nothing is faked.
* No AI key is configured: research brief, outline, script skeleton, shot list and SEO are deterministic
  templates filled with evidence; the user writes the actual script.
* Local work (captions, assembly, thumbnail, technical QA) runs on FFmpeg on the user's PC.
* The final stage creates an immutable VideoPackage version and submits it to the M1 approval gate.
  Nothing is uploaded or published here.
"""
from __future__ import annotations

import re
import shutil
import unicodedata
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import AppError, Conflict, ValidationFailed
from app.models import PackageState, VideoPackage
from app.models_launch import ChannelPlan, ContentIdea
from app.models_production import (
    ProductionAsset,
    ProductionProject,
    ProductionQaRun,
    ProductionStage,
    ProductionTask,
    ProductionTemplate,
)
from app.models_research import MarketBrief
from app.services import media
from app.services import packages as pk
from app.services.scope import get_scoped, get_workspace
from app.services.system import ensure_not_paused

SHORT, LONG = "short_candidate", "long_form_candidate"
PLACEHOLDER = re.compile(r"\[(?:VIẾT|WRITE)[^\]]*\]")
ACTIVE_STATUSES = ("in_production", "waiting_manual", "qa_failed", "ready_for_approval")


def _now() -> datetime:
    return datetime.now(UTC)


def _vi(lang: str | None) -> bool:
    return (lang or "").split("-")[0].lower() == "vi"


def _t(lang: str | None, vi: str, en: str) -> str:
    return vi if _vi(lang) else en


# ------------------------------------------------------------------------------------------- stage table
# key, mode, deps
STAGES: list[tuple[str, str, list[str]]] = [
    ("topic", "auto", []),
    ("research", "hybrid", ["topic"]),
    ("outline", "auto", ["topic"]),
    ("script", "manual", ["outline"]),
    ("shotlist", "auto", ["script"]),
    ("voiceover", "hybrid", ["script"]),
    ("visuals", "manual", ["shotlist"]),
    ("music", "manual", ["script"]),
    ("captions", "auto", ["voiceover"]),
    ("assembly", "auto", ["voiceover", "visuals", "music", "captions"]),
    ("thumbnail", "auto", ["visuals"]),
    ("seo", "auto", ["voiceover", "research", "visuals"]),
    ("qa_technical", "auto", ["assembly", "thumbnail"]),
    ("qa_editorial", "hybrid", ["script", "research", "seo"]),
    ("qa_rights", "hybrid", ["assembly"]),
    ("package", "auto", ["qa_technical", "qa_editorial", "qa_rights"]),
]
DEPS = {k: d for k, _, d in STAGES}
STAGE_LABEL_VI = {
    "topic": "Chủ đề được duyệt", "research": "Research brief & nguồn", "outline": "Dàn ý", "script": "Kịch bản & fact-check",
    "shotlist": "Shot list / prompt hình ảnh", "voiceover": "Giọng đọc", "visuals": "Hình ảnh / video",
    "music": "Nhạc nền / SFX (có giấy phép)", "captions": "Phụ đề", "assembly": "Dựng video (FFmpeg)",
    "thumbnail": "Thumbnail", "seo": "SEO & chapter", "qa_technical": "QA kỹ thuật", "qa_editorial": "QA nội dung",
    "qa_rights": "QA bản quyền & chính sách", "package": "Đóng gói & gửi duyệt",
}


def _dependents(keys: set[str]) -> set[str]:
    out = set(keys)
    changed = True
    while changed:
        changed = False
        for k, deps in DEPS.items():
            if k not in out and out & set(deps):
                out.add(k)
                changed = True
    return out


# ------------------------------------------------------------------------------------------- paths
def project_dir(p: ProductionProject) -> Path:
    return get_settings().media_root / f"ws{p.workspace_id}" / f"p{p.id}"


def ensure_dirs(p: ProductionProject) -> dict[str, Path]:
    base = project_dir(p)
    dirs = {"base": base, "assets": base / "assets", "renders": base / "renders", "inbox": base / "inbox"}
    for sub in ("voiceover", "visuals", "music", "thumbnail"):
        dirs[f"inbox_{sub}"] = base / "inbox" / sub
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    return dirs


def abs_path(a: ProductionAsset) -> Path:
    return get_settings().media_root / a.rel_path


def _rel(path: Path) -> str:
    return path.resolve().relative_to(get_settings().media_root.resolve()).as_posix()


# ------------------------------------------------------------------------------------------- templates
def _structure(fmt: str, lang: str) -> list[dict]:
    if fmt == SHORT:
        rows = [("hook", 0.12, "Mở đầu (0–3 giây)", "Hook (0–3 s)", "Một câu gây tò mò hoặc câu hỏi trực diện", "One curiosity line or direct question"),
                ("setup", 0.30, "Bối cảnh", "Setup", "Nói rõ vấn đề trong 1–2 câu", "State the problem in 1–2 sentences"),
                ("reveal", 0.43, "Giải đáp", "Reveal", "Câu trả lời chính, cụ thể, có số liệu có nguồn", "The main answer, concrete, sourced"),
                ("loop", 0.15, "Kết & vòng lặp", "Payoff / loop", "Câu chốt nối lại hook hoặc gợi xem tiếp", "Closing line that loops to the hook")]
    else:
        rows = [("hook", 0.06, "Mở đầu gây tò mò", "Hook", "Câu hỏi/hình ảnh mạnh nhất trong 15–30 giây đầu", "Strongest question/visual in the first 15–30 s"),
                ("promise", 0.06, "Lời hứa", "Promise", "Người xem sẽ hiểu được gì sau video", "What the viewer will understand by the end"),
                ("context", 0.18, "Bối cảnh", "Context", "Kiến thức nền cần có", "Background the viewer needs"),
                ("point1", 0.20, "Ý chính 1", "Point 1", "Ý quan trọng nhất, có ví dụ", "Most important point, with an example"),
                ("point2", 0.20, "Ý chính 2", "Point 2", "Ý tiếp theo, có số liệu/nguồn", "Next point, with sourced data"),
                ("point3", 0.15, "Ý chính 3", "Point 3", "Góc nhìn riêng / hiểu lầm phổ biến", "Your angle / common misconception"),
                ("payoff", 0.10, "Kết luận", "Payoff", "Trả lời trọn vẹn câu hỏi ở hook", "Fully answer the hook question"),
                ("cta", 0.05, "Kêu gọi", "Call to action", "Gợi ý video tiếp theo trong playlist", "Point to the next video in the playlist")]
    vi = _vi(lang)
    return [{"key": k, "weight": w, "label": lv if vi else le, "guide": gv if vi else ge} for k, w, lv, le, gv, ge in rows]


def derive_templates(s: Session, ws_id: int) -> list[ProductionTemplate]:
    """One default template per format from the latest market brief's winning references."""
    ws = get_workspace(s, ws_id)
    brief = s.scalar(select(MarketBrief).where(MarketBrief.workspace_id == ws_id).order_by(MarketBrief.id.desc()).limit(1))
    plan = s.scalar(select(ChannelPlan).where(ChannelPlan.workspace_id == ws_id).order_by(ChannelPlan.version.desc()).limit(1))
    p = brief.payload if brief else {}
    principles = ((plan.payload or {}).get("visual_brief") or {}).get("thumbnail_system", []) if plan else []
    out = []
    for fmt in (LONG, SHORT):
        tts = [t for t in (p.get("title_templates") or {}).get(fmt, []) if t.get("videos", 0) >= 2]
        tts.sort(key=lambda t: -(t.get("median_ratio") or 0))
        refs = [{"video_id": e["video_id"], "title": e["title"], "url": e["url"], "ratio": e.get("ratio"),
                 "use": "pattern_only"} for e in (p.get("outliers") or {}).get(fmt, [])[:5]]
        existing = s.scalar(select(ProductionTemplate).where(ProductionTemplate.workspace_id == ws_id,
                                                             ProductionTemplate.format == fmt,
                                                             ProductionTemplate.source == "derived"))
        t = existing or ProductionTemplate(workspace_id=ws_id, format=fmt, source="derived")
        t.name = _t(ws.language, "Mẫu Shorts từ video vượt trội" if fmt == SHORT else "Mẫu video dài từ video vượt trội",
                    "Shorts template from outliers" if fmt == SHORT else "Long-form template from outliers")
        t.hook_type = tts[0]["template"] if tts else ("question" if fmt == SHORT else "how_it_works")
        t.structure = _structure(fmt, ws.language)
        t.pacing = {"words_per_second": 2.6 if _vi(ws.language) else 2.5, "cut_every_seconds": 2.5 if fmt == SHORT else 6,
                    "burn_captions": fmt == SHORT, "kind": "heuristic",
                    "note": _t(ws.language, "Nhịp cắt là gợi ý chung, chưa đo từ video đối thủ.",
                               "Cut rhythm is a general heuristic, not measured from competitors.")}
        t.title_patterns = [{"template": x["template"], "videos": x["videos"], "median_ratio": x.get("median_ratio")} for x in tts[:3]]
        t.thumbnail_principles = principles
        t.references = refs
        if existing is None:
            t.is_default = not s.scalar(select(ProductionTemplate.id).where(ProductionTemplate.workspace_id == ws_id,
                                                                           ProductionTemplate.format == fmt,
                                                                           ProductionTemplate.is_default.is_(True)))
            s.add(t)
        out.append(t)
    s.commit()
    return out


def template_for(s: Session, ws_id: int, fmt: str) -> ProductionTemplate:
    from app.services.audience import learning_signals
    cands = list(s.scalars(select(ProductionTemplate).where(ProductionTemplate.workspace_id == ws_id, ProductionTemplate.format == fmt)
                           .order_by(ProductionTemplate.is_default.desc(), ProductionTemplate.id)))
    perf = learning_signals(s, ws_id).get("template", {})
    better = [c for c in cands if perf.get(c.name, 1.0) >= 1.2]       # a template that clearly wins on your channel
    t = max(better, key=lambda c: perf[c.name]) if better else (cands[0] if cands else None)
    if t is None:
        derive_templates(s, ws_id)
        t = s.scalar(select(ProductionTemplate).where(ProductionTemplate.workspace_id == ws_id, ProductionTemplate.format == fmt))
    return t


def template_out(t: ProductionTemplate) -> dict:
    return {"id": t.id, "name": t.name, "format": t.format, "is_default": t.is_default, "hook_type": t.hook_type,
            "structure": t.structure, "pacing": t.pacing, "title_patterns": t.title_patterns,
            "thumbnail_principles": t.thumbnail_principles, "references": t.references, "source": t.source,
            "updated_at": t.updated_at.isoformat()}


# ------------------------------------------------------------------------------------------- planner
def schedule_ideas(s: Session, ws_id: int, start: date | None = None) -> dict:
    """Give every selected idea without a slot a planned publish date following the plan cadence."""
    ws = get_workspace(s, ws_id)
    plan = s.scalar(select(ChannelPlan).where(ChannelPlan.workspace_id == ws_id).order_by(ChannelPlan.version.desc()).limit(1))
    cad = ((plan.payload or {}).get("cadence") if plan else None) or {"long_form_per_week": 1, "shorts_per_week": 3}
    start = start or (_now().date() + timedelta(days=1))
    per_week = {LONG: cad.get("long_form_per_week") or 0, SHORT: cad.get("shorts_per_week") or 0}
    ideas = list(s.scalars(select(ContentIdea).where(ContentIdea.workspace_id == ws_id, ContentIdea.status == "selected")
                           .order_by(ContentIdea.rank.is_(None), ContentIdea.rank, ContentIdea.id)))
    # M7 feedback loop: pillars that perform better on YOUR channel (medium/high confidence only) go first
    from app.services.audience import learning_signals
    boost = learning_signals(s, ws_id).get("pillar", {})
    ideas.sort(key=lambda i: -(boost.get(i.pillar or "", 1.0)))       # stable: keeps rank order inside a pillar
    assigned = 0
    for fmt in (LONG, SHORT):
        taken = sorted(i.planned_for for i in ideas if i.format == fmt and i.planned_for)
        nxt = max(taken[-1] + timedelta(days=1), start) if taken else start
        step = 7 / per_week[fmt] if per_week[fmt] else 7
        k = 0
        for i in ideas:
            if i.format != fmt or i.planned_for:
                continue
            i.planned_for = nxt + timedelta(days=round(k * step))
            k += 1
            assigned += 1
    s.commit()
    return {"assigned": assigned, "cadence": per_week, "start": start.isoformat(), "timezone": ws.timezone}


def planner(s: Session, ws_id: int) -> dict:
    get_workspace(s, ws_id)
    ideas = list(s.scalars(select(ContentIdea).where(ContentIdea.workspace_id == ws_id, ContentIdea.status == "selected")))
    projects = {p.idea_id: p for p in s.scalars(select(ProductionProject).where(ProductionProject.workspace_id == ws_id,
                                                                               ProductionProject.status != "cancelled"))}
    items = []
    for i in ideas:
        p = projects.get(i.id)
        items.append({"idea_id": i.id, "title": i.title, "format": i.format, "pillar": i.pillar,
                      "planned_for": i.planned_for.isoformat() if i.planned_for else None, "is_experiment": i.is_experiment,
                      "project_id": p.id if p else None, "project_status": p.status if p else None,
                      "progress": _progress(p) if p else None})
    items.sort(key=lambda x: (x["planned_for"] is None, x["planned_for"] or "", x["idea_id"]))
    return {"items": items, "unscheduled": sum(1 for x in items if not x["planned_for"])}


# ------------------------------------------------------------------------------------------- project lifecycle
def create_project(s: Session, ws_id: int, idea_id: int, actor: str) -> ProductionProject:
    ensure_not_paused(s)
    idea = get_scoped(s, ContentIdea, idea_id, ws_id)
    existing = s.scalar(select(ProductionProject).where(ProductionProject.idea_id == idea.id,
                                                        ProductionProject.status != "cancelled"))
    if existing:
        return existing
    if idea.status == "rejected":
        raise Conflict("Ý tưởng đã bị loại, hãy khôi phục trước", code="idea_rejected")
    idea.status = "selected"
    tpl = template_for(s, ws_id, idea.format)
    p = ProductionProject(workspace_id=ws_id, idea_id=idea.id, template_id=tpl.id if tpl else None, title=idea.title,
                          format=idea.format, language=idea.language, planned_publish_date=idea.planned_for,
                          created_by=actor, options={"burn_captions": idea.format == SHORT})
    s.add(p)
    s.flush()
    for i, (key, mode, _) in enumerate(STAGES):
        s.add(ProductionStage(workspace_id=ws_id, project_id=p.id, position=i, key=key, mode=mode))
    s.commit()
    ensure_dirs(p)
    advance(s, ws_id, p.id, actor)
    return p


def stage(p: ProductionProject, key: str) -> ProductionStage:
    return next(x for x in p.stages if x.key == key)


def _done(st: ProductionStage) -> bool:
    return st.status in ("done", "skipped")


def _set(st: ProductionStage, status: str, *, detail: dict | None = None, error: str | None = None, provider: str | None = None):
    st.status = status
    st.error = error
    if detail is not None:
        st.detail = detail
    if provider:
        st.provider = provider
    st.started_at = st.started_at or _now()
    st.finished_at = _now() if status in ("done", "skipped", "failed") else None


def _open_task(s: Session, p: ProductionProject, key: str) -> ProductionTask | None:
    return s.scalar(select(ProductionTask).where(ProductionTask.project_id == p.id, ProductionTask.stage_key == key,
                                                 ProductionTask.status == "open"))


def _task(s: Session, p: ProductionProject, key: str, title: str, instructions: str, *, tool: str | None = None,
          prompts: list[dict] | None = None, expected: dict | None = None) -> ProductionTask:
    t = _open_task(s, p, key)
    if t is None:
        t = ProductionTask(workspace_id=p.workspace_id, project_id=p.id, stage_key=key, title=title, tool=tool,
                           instructions=instructions, prompts=prompts or [], expected=expected or {})
        s.add(t)
    else:
        t.title, t.instructions, t.tool, t.prompts, t.expected = title, instructions, tool, prompts or [], expected or {}
    return t


def _close_tasks(s: Session, p: ProductionProject, key: str, actor: str | None, note: str) -> None:
    for t in s.scalars(select(ProductionTask).where(ProductionTask.project_id == p.id, ProductionTask.stage_key == key,
                                                    ProductionTask.status == "open")):
        t.status, t.resolved_by, t.resolved_at, t.resolution_note = "done", actor, _now(), note


def assets(s: Session, p: ProductionProject, kind: str | tuple[str, ...], active_only: bool = True) -> list[ProductionAsset]:
    kinds = (kind,) if isinstance(kind, str) else kind
    q = select(ProductionAsset).where(ProductionAsset.project_id == p.id, ProductionAsset.kind.in_(kinds))
    if active_only:
        q = q.where(ProductionAsset.active.is_(True))
    return list(s.scalars(q.order_by(ProductionAsset.position, ProductionAsset.id)))


def invalidate(s: Session, p: ProductionProject, keys: set[str], reason: str) -> list[str]:
    """Reset the given stages and everything downstream (auto/QA results are recomputed; manual work with
    real artifacts is re-validated on the next advance)."""
    reset = []
    for st in p.stages:
        if st.key in _dependents(keys) and st.status != "pending":
            if st.key == "music" and st.status == "skipped":
                continue
            st.status, st.error, st.finished_at = "pending", None, None
            st.detail = {**(st.detail or {}), "reset_reason": reason}
            reset.append(st.key)
    return reset


def advance(s: Session, ws_id: int, project_id: int, actor: str, *, max_rounds: int = 3) -> ProductionProject:
    """Run every stage whose dependencies are satisfied. Each stage runs at most once per round."""
    ensure_not_paused(s)
    p = get_scoped(s, ProductionProject, project_id, ws_id)
    if p.status == "cancelled":
        raise Conflict("Dự án đã huỷ", code="project_cancelled")
    for _ in range(max_rounds):
        progressed = False
        for st in p.stages:
            if _done(st) or not all(_done(stage(p, d)) for d in DEPS[st.key]):
                continue
            before = st.status
            st.attempts += 1
            try:
                HANDLERS[st.key](s, p, st, actor)
            except media.MediaError as e:
                _set(st, "failed", error=e.message)
            except AppError as e:
                _set(st, "failed", error=e.message)
            s.flush()
            if _done(st) and before != st.status:
                progressed = True
        if not progressed:
            break
    _update_status(p)
    s.commit()
    return p


def _update_status(p: ProductionProject) -> None:
    by = {st.key: st for st in p.stages}
    if p.status == "cancelled":
        return
    if by["package"].status == "done":
        p.status = "submitted"
    elif any(by[k].status == "failed" for k in ("qa_technical", "qa_editorial", "qa_rights")):
        p.status = "qa_failed"
    elif all(_done(by[k]) for k in ("qa_technical", "qa_editorial", "qa_rights")):
        p.status = "ready_for_approval"
    elif any(st.status == "waiting_for_manual_action" for st in p.stages):
        p.status = "waiting_manual"
    else:
        p.status = "in_production"


def _progress(p: ProductionProject) -> dict:
    done = sum(1 for st in p.stages if _done(st))
    return {"done": done, "total": len(p.stages),
            "waiting": [st.key for st in p.stages if st.status == "waiting_for_manual_action"],
            "failed": [st.key for st in p.stages if st.status == "failed"]}


# ------------------------------------------------------------------------------------------- stage handlers
def _idea(s: Session, p: ProductionProject) -> ContentIdea | None:
    return s.get(ContentIdea, p.idea_id) if p.idea_id else None


def h_topic(s, p, st, actor):
    idea = _idea(s, p)
    _set(st, "done", detail={"idea_id": p.idea_id, "rule": "Ý tưởng đã được bạn chọn trong Channel Launch Studio",
                             "is_experiment": idea.is_experiment if idea else True,
                             "label": (idea.is_experiment and "experiment" or "proven_pattern") if idea else "manual"})


def h_research(s, p, st, actor):
    idea = _idea(s, p)
    if not p.brief:
        p.brief = {
            "topic": p.title, "format": p.format, "pillar": idea.pillar if idea else None,
            "audience": idea.audience if idea else {}, "primary_keyword": idea.primary_keyword if idea else None,
            "secondary_keywords": idea.secondary_keywords if idea else [],
            "competitor_refs": idea.competitor_refs if idea else [], "pattern": idea.pattern if idea else {},
            "evidence": idea.evidence if idea else {}, "adaptation_plan": idea.adaptation_plan if idea else None,
            "questions_to_answer": [q for q in [(idea.audience or {}).get("insight") if idea and (idea.audience or {}).get("kind") == "observed" else None] if q],
            "kind": "evidence_snapshot",
        }
    if len(p.sources or []) >= 1:
        _close_tasks(s, p, "research", actor, "sources added")
        _set(st, "done", detail={"sources": len(p.sources)})
        return
    _task(s, p, "research", _t(p.language, "Thêm nguồn tham khảo đáng tin cậy", "Add trustworthy sources"),
          _t(p.language, "Thêm ít nhất 1 nguồn (khuyến nghị ≥ 2) cho các số liệu/khẳng định trong video: bài báo khoa học, "
                         "trang của cơ quan chính thức (NASA, ESA…), sách. Video đối thủ KHÔNG phải là nguồn.",
             "Add at least 1 source (2+ recommended) for the facts/claims: papers, official agencies, books. "
             "Competitor videos are NOT sources."),
          tool="manual", expected={"kind": "sources", "min_count": 1})
    _set(st, "waiting_for_manual_action", detail={"sources": 0})


def h_outline(s, p, st, actor):
    tpl = s.get(ProductionTemplate, p.template_id) if p.template_id else None
    idea = _idea(s, p)
    target = (idea.target_duration_seconds if idea and idea.target_duration_seconds else (45 if p.format == SHORT else 600))
    structure = tpl.structure if tpl else _structure(p.format, p.language)
    wps = (tpl.pacing or {}).get("words_per_second", 2.5) if tpl else 2.5
    p.outline = [{"key": x["key"], "label": x["label"], "guide": x["guide"],
                  "target_seconds": round(target * x["weight"], 1), "target_words": int(target * x["weight"] * wps)}
                 for x in structure]
    _set(st, "done", detail={"sections": len(p.outline), "target_seconds": target, "template_id": p.template_id})


def _draft_script(p: ProductionProject) -> dict:
    aud = (p.brief or {}).get("audience") or {}
    q = aud.get("insight") if aud.get("kind") == "observed" else None      # only real viewer comments, never stats
    kwp = ((p.brief or {}).get("primary_keyword") or {}).get("phrase") or p.title
    secs = []
    for o in p.outline:
        hint = o["guide"]
        if o["key"] == "hook" and q:
            hint += _t(p.language, f" — có thể mở bằng câu hỏi thật của khán giả: “{q[:160]}”",
                       f" — you can open with a real audience question: “{q[:160]}”")
        if o["key"] in ("promise", "setup"):
            hint += _t(p.language, f" — nhắc tự nhiên từ khoá “{kwp}”", f" — mention “{kwp}” naturally")
        secs.append({"key": o["key"], "label": o["label"], "target_words": o["target_words"],
                     "text": f"[{_t(p.language, 'VIẾT', 'WRITE')}: {hint}, ~{o['target_words']} {_t(p.language, 'chữ', 'words')}]"})
    return {"revision": 1, "status": "draft", "sections": secs, "generated": "template_skeleton", "updated_by": "system"}


def has_placeholders(script: dict) -> bool:
    return any(PLACEHOLDER.search(x.get("text") or "") for x in script.get("sections", []))


def script_text(p: ProductionProject) -> str:
    return "\n\n".join(x["text"].strip() for x in (p.script or {}).get("sections", []) if (x.get("text") or "").strip())


def h_script(s, p, st, actor):
    if not p.script:
        p.script = _draft_script(p)
    sc = p.script
    if sc.get("status") == "ready" and not has_placeholders(sc) and script_text(p):
        _close_tasks(s, p, "script", actor, f"script revision {sc['revision']} ready")
        _set(st, "done", detail={"revision": sc["revision"], "words": len(script_text(p).split())})
        return
    _task(s, p, "script", _t(p.language, "Viết kịch bản và kiểm tra sự thật", "Write the script and fact-check it"),
          _t(p.language, "Chưa có khoá AI nên app chỉ dựng khung kịch bản theo mẫu. Thay mọi chỗ [VIẾT: …] bằng lời của bạn, "
                         "dựa trên nguồn đã thêm, rồi bấm “Kịch bản sẵn sàng”. Không chép lời thoại của video đối thủ.",
             "No AI key yet, so the app only builds a template skeleton. Replace every [WRITE: …] with your own words, "
             "based on your sources, then press “Script ready”. Never copy competitor narration."),
          tool="manual", expected={"kind": "script_ready"})
    _set(st, "waiting_for_manual_action", detail={"revision": sc.get("revision"), "placeholders": has_placeholders(sc)})


def h_shotlist(s, p, st, actor):
    w, h = media.SHORT_RES if p.format == SHORT else media.LONG_RES
    ar = "9:16" if p.format == SHORT else "16:9"
    shots = []
    for sec in p.script["sections"]:
        first = (media.split_sentences(sec["text"]) or [sec["text"]])[0][:220]
        shots.append({"section": sec["key"], "label": sec["label"], "aspect_ratio": ar, "resolution": f"{w}x{h}",
                      "visual_prompt": _t(p.language,
                                          f"Ảnh minh hoạ {ar}, phong cách giáo dục rõ ràng, không chữ, không logo, không nhân vật có thật: {first}",
                                          f"{ar} illustrative image, clean educational style, no text, no logos, no real people: {first}"),
                      "on_screen_text": sec["label"]})
    p.shotlist = shots
    _set(st, "done", detail={"shots": len(shots), "kind": "template_from_script"})


VOICE_PROVIDERS = ("auto", "manual", "espeak", "elevenlabs")
GENERATED_VOICE = ("local_tts", "ai_tts")


def ws_voice(s: Session, ws_id: int) -> dict:
    from app.models import WorkspaceSetting
    row = s.scalar(select(WorkspaceSetting).where(WorkspaceSetting.workspace_id == ws_id, WorkspaceSetting.key == "voice"))
    return row.value if row and isinstance(row.value, dict) else {}


def _voice_provider(s: Session, p: ProductionProject) -> tuple[str, str | None]:
    """Returns (provider, reason_if_manual)."""
    from app.integrations import elevenlabs
    want = (p.options or {}).get("voice_provider") or get_settings().voice_provider
    v = ws_voice(s, p.workspace_id)
    el_ready = elevenlabs.configured() and bool(v.get("voice_id"))
    if want in ("auto", "elevenlabs") and el_ready:
        return "elevenlabs", None
    if want == "elevenlabs":
        return "manual", ("Chưa có ElevenLabs API key trong Cài đặt." if not elevenlabs.configured()
                          else "Kênh này chưa chọn giọng ElevenLabs (Cài đặt → Giọng đọc theo kênh).")
    if want in ("auto", "espeak") and media.tool_status()["espeak"]:
        return "espeak", None
    return "manual", None


def _elevenlabs_voice(s, p, st, rev, mine) -> ProductionAsset:
    """Script read in as few requests as the model allows (natural flow across sections); exact section times
    come from ElevenLabs' character alignment. Chunks are cached by (voice, model, text): an unchanged chunk is
    never billed twice."""
    import hashlib
    import json as _json
    from app.integrations import elevenlabs
    v = ws_voice(s, p.workspace_id)
    client = elevenlabs.get_client()
    try:
        models = client.models()
    except Exception:  # noqa: BLE001
        models = elevenlabs.MODELS
    lang = (p.language or "en").split("-")[0]
    m = elevenlabs.pick_model(models, lang, v.get("model_id"))
    if m is None:
        raise elevenlabs.ElevenLabsError(f"Không có model ElevenLabs nào hỗ trợ ngôn ngữ “{lang}”", code="elevenlabs_no_model")
    model, limit = m["id"], int(m.get("max_characters") or 5000)
    secs = p.script["sections"]
    sep = "\n\n"
    chunks, cur = [], []
    for i, sec in enumerate(secs):                       # group whole sections up to the model's request limit
        if cur and len(sep.join(secs[j]["text"] for j in cur + [i])) > min(limit, 4500):
            chunks.append(cur)
            cur = []
        cur.append(i)
    chunks.append(cur)
    d = ensure_dirs(p)
    cache = d["assets"] / "_tts_cache"
    cache.mkdir(exist_ok=True)
    files, local_times, spent, reused, req_ids = [], [], 0, 0, []
    for ch in chunks:
        text = sep.join(secs[i]["text"] for i in ch)
        h = hashlib.sha256(f"{v['voice_id']}|{model}|{lang}|{text}".encode()).hexdigest()[:20]
        f, meta_f = cache / f"el_{h}.mp3", cache / f"el_{h}.json"
        if f.exists() and meta_f.exists():
            meta = _json.loads(meta_f.read_text("utf-8"))
            reused += len(ch)
        else:
            meta = client.tts_timed(v["voice_id"], text, f, model_id=model, language_code=lang)
            meta_f.write_text(_json.dumps({k: meta[k] for k in ("starts", "ends", "character_cost")}), "utf-8")
            spent += int(meta.get("character_cost") or len(text))
            req_ids.append(meta.get("request_id"))
        starts, ends = meta.get("starts") or [], meta.get("ends") or []
        dur = media.probe(f).duration or 0.0
        pos, times = 0, []
        for i in ch:
            n = len(secs[i]["text"])
            if len(starts) >= len(text) and n:
                t0, t1 = starts[pos], ends[pos + n - 1]
            else:                                         # no alignment: proportional estimate
                t0, t1 = dur * pos / max(len(text), 1), dur * (pos + n) / max(len(text), 1)
            times.append((t0, t1))
            pos += n + len(sep)
        files.append(f)
        local_times.append(times)
    out = d["assets"] / f"voice_el_r{rev}_{v['voice_id'][:8]}_{model}.wav"
    offsets = media.concat_audio(files, out, gap=0.3)
    section_times = []
    for (c0, _c1), times in zip(offsets, local_times):
        section_times += [(round(c0 + a, 3), round(c0 + b, 3)) for a, b in times]
    for old in mine:
        old.active = False
    return _register(s, p, out, "voiceover", origin="ai_tts", ai_generated=True,
                     license="ElevenLabs — quyền dùng thương mại theo gói ElevenLabs của bạn",
                     provenance={"tool": "elevenlabs", "provider": "elevenlabs", "voice_id": v["voice_id"],
                                 "voice_name": v.get("voice_name"), "model_id": model, "language": lang,
                                 "model_requested": v.get("model_id"), "script_revision": rev, "requests": len(chunks),
                                 "characters_billed": spent, "sections_reused_from_cache": reused,
                                 "request_ids": [x for x in req_ids if x],
                                 "section_times": [{"key": sec["key"], "start": t0, "end": t1}
                                                   for sec, (t0, t1) in zip(secs, section_times)]})


def h_voiceover(s, p, st, actor):
    rev = p.script.get("revision")
    mine = [a for a in assets(s, p, "voiceover")]
    user_voice = [a for a in mine if a.origin not in GENERATED_VOICE]
    if user_voice:
        _close_tasks(s, p, "voiceover", actor, "voice imported")
        a = user_voice[-1]
        _set(st, "done", provider="imported", detail={"asset_id": a.id, "duration": a.duration_seconds,
                                                      "timing": "estimated", "script_revision": rev})
        return
    provider, reason = _voice_provider(s, p)
    wv = ws_voice(s, p.workspace_id)
    gen = [a for a in mine if a.origin in GENERATED_VOICE and (a.provenance or {}).get("script_revision") == rev
           and ((a.provenance or {}).get("provider") or ("espeak" if a.origin == "local_tts" else "")) == provider
           and (provider != "elevenlabs" or ((a.provenance or {}).get("voice_id") == wv.get("voice_id")
                                             and "language" in (a.provenance or {})          # v2 pipeline (language-aware)
                                             and (a.provenance or {}).get("model_requested") == wv.get("model_id")))]
    if gen:
        _set(st, "done", provider=provider, detail={"asset_id": gen[-1].id, "duration": gen[-1].duration_seconds,
                                                    "timing": "exact", "script_revision": rev})
        return
    if provider == "elevenlabs":
        a = _elevenlabs_voice(s, p, st, rev, mine)
        _close_tasks(s, p, "voiceover", actor, "ElevenLabs voice generated")
        _set(st, "done", provider="elevenlabs", detail={"asset_id": a.id, "duration": a.duration_seconds, "timing": "exact",
                                                        "script_revision": rev, "voice": a.provenance.get("voice_name"),
                                                        "characters_billed": a.provenance.get("characters_billed")})
        return
    if provider == "espeak":
        d = ensure_dirs(p)
        parts = []
        for i, sec in enumerate(p.script["sections"]):
            parts.append(media.espeak_tts(d["assets"] / f"_tts_{i}.wav", sec["text"], p.language))
        out = d["assets"] / f"voice_tts_r{rev}.wav"
        times = media.concat_audio(parts, out)
        for x in parts:
            x.unlink(missing_ok=True)
        for old in mine:
            old.active = False
        a = _register(s, p, out, "voiceover", origin="local_tts", ai_generated=True, license="generated locally (espeak-ng)",
                      provenance={"tool": "espeak-ng", "provider": "espeak", "script_revision": rev,
                                  "section_times": [{"key": sec["key"], "start": t0, "end": t1}
                                                    for sec, (t0, t1) in zip(p.script["sections"], times)],
                                  "note": "Giọng máy cục bộ để căn thời gian; nên thay bằng giọng thật trước khi đăng."})
        _set(st, "done", provider="espeak", detail={"asset_id": a.id, "duration": a.duration_seconds, "timing": "exact",
                                                    "script_revision": rev, "warning": "synthetic_draft_voice"})
        return
    _task(s, p, "voiceover", _t(p.language, "Thu âm hoặc tạo giọng đọc", "Record or generate the voice-over"),
          _t(p.language, "Chưa dùng được giọng tự động cho kênh này (ElevenLabs cần API key trong Cài đặt và giọng đã chọn cho kênh). Thu âm giọng của bạn hoặc "
                         "tạo bằng công cụ bạn có quyền dùng, theo đúng kịch bản bên dưới, rồi thả file vào thư mục inbox/voiceover "
                         "hoặc tải lên. Ghi rõ nếu là giọng AI.",
             "No voice provider connected (ElevenLabs needs the app's own API key). Record yourself or use a tool you are "
             "licensed for, following the script below, then drop the file into inbox/voiceover or upload it. Say if it is AI."),
          tool="ElevenLabs / micro", prompts=[{"section": x["key"], "text": x["text"]} for x in p.script["sections"]],
          expected={"kind": "voiceover", "min_count": 1, "drop_folder": "inbox/voiceover", "reason": reason})
    _set(st, "waiting_for_manual_action", provider="manual", detail={"reason": reason} if reason else None)


def min_visuals(p: ProductionProject) -> int:
    return max(1, len(p.script.get("sections", [])))


def h_visuals(s, p, st, actor):
    vis = assets(s, p, ("image", "video_clip"))
    need = min_visuals(p)
    if len(vis) >= need:
        _close_tasks(s, p, "visuals", actor, f"{len(vis)} visuals")
        _set(st, "done", detail={"visuals": len(vis), "required": need,
                                 "local_cards": sum(1 for a in vis if a.origin == "generated_local")})
        return
    _task(s, p, "visuals", _t(p.language, f"Tạo {need - len(vis)} hình ảnh/video còn thiếu", f"Create {need - len(vis)} missing visuals"),
          _t(p.language, "Chọn ảnh/video thật cho từng phần: tìm trong thư viện NASA (miễn phí) hoặc Pexels ngay trong app, "
                         "hoặc tự tạo bằng công cụ AI (Google Flow chưa có API: gửi prompt bên dưới, tải kết quả về, thả vào "
                         "inbox/visuals với tên s1_, s2_… hoặc tải lên). “Tạo thẻ chữ tạm” chỉ để làm bản nháp. "
                         "Không dùng hình/cảnh quay của kênh khác.",
             "Image/video tools (e.g. Google Flow) have no supported API here: submit the prompts below yourself, download "
             "the results and drop them into inbox/visuals (name them s1_, s2_… in order) or upload. Or press “Local text "
             "cards” for a draft. Never use other channels' footage."),
          tool="NASA / Pexels / công cụ AI", prompts=[{"section": x["section"], "prompt": x["visual_prompt"],
                                                     "aspect_ratio": x["aspect_ratio"]} for x in p.shotlist],
          expected={"kind": "visuals", "min_count": need, "drop_folder": "inbox/visuals"})
    _set(st, "waiting_for_manual_action", detail={"visuals": len(vis), "required": need})


def h_music(s, p, st, actor):
    mus = assets(s, p, ("music", "sfx"))
    if mus:
        _close_tasks(s, p, "music", actor, "music imported")
        _set(st, "done", detail={"tracks": len(mus)})
        return
    _task(s, p, "music", _t(p.language, "Chọn nhạc nền có giấy phép (hoặc bỏ qua)", "Pick licensed music (or skip)"),
          _t(p.language, "Tải nhạc từ thư viện bạn có quyền dùng (YouTube Audio Library, Epidemic Sound…), thả vào inbox/music "
                         "và ghi giấy phép. Có thể bỏ qua nếu video không cần nhạc.",
             "Download a track from a library you are licensed for (YouTube Audio Library, Epidemic Sound…), drop it into "
             "inbox/music and record the licence. You may skip if no music is needed."),
          tool="Thư viện nhạc", expected={"kind": "music", "min_count": 1, "optional": True, "drop_folder": "inbox/music"})
    _set(st, "waiting_for_manual_action")


def _voice(s, p) -> ProductionAsset | None:
    vid = stage(p, "voiceover").detail.get("asset_id")
    return s.get(ProductionAsset, vid) if vid else None


def section_times(s, p) -> tuple[list[tuple[str, str, float, float]], str]:
    """[(key, text, start, end)] for the current script, exact when the voice was made per section."""
    v = _voice(s, p)
    secs = p.script["sections"]
    times = (v.provenance or {}).get("section_times") if v else None
    if times and (v.provenance or {}).get("script_revision") == p.script.get("revision") and len(times) == len(secs):
        return [(x["key"], x["text"], t["start"], t["end"]) for x, t in zip(secs, times)], "exact"
    total = (v.duration_seconds if v and v.duration_seconds else sum(len(x["text"].split()) for x in secs) / 2.5)
    lens = [max(len(x["text"]), 1) for x in secs]
    out, t = [], 0.0
    for x, n in zip(secs, lens):
        d = total * n / sum(lens)
        out.append((x["key"], x["text"], round(t, 3), round(t + d, 3)))
        t += d
    return out, "estimated"


def h_captions(s, p, st, actor):
    times, mode = section_times(s, p)
    srt = media.build_srt([(txt, a, b) for _, txt, a, b in times])
    d = ensure_dirs(p)
    out = d["assets"] / f"captions_r{p.script['revision']}.srt"
    out.write_text(srt, encoding="utf-8")
    for old in assets(s, p, "subtitle"):
        old.active = False
    a = _register(s, p, out, "subtitle", origin="generated_local", license="own (generated from your script)",
                  provenance={"timing": mode, "script_revision": p.script["revision"]})
    _set(st, "done", detail={"asset_id": a.id, "cues": srt.count(" --> "), "timing": mode})


def _segments(s, p, total: float) -> list[media.Segment]:
    vis = assets(s, p, ("image", "video_clip"))
    times, _ = section_times(s, p)
    by_sec: dict[str, list[ProductionAsset]] = {}
    for a in vis:
        k = (a.provenance or {}).get("section_key")
        if k:
            by_sec.setdefault(k, []).append(a)
    segs: list[media.Segment] = []
    if by_sec and all(k in by_sec for k, *_ in times):
        for i, (k, _, a0, b0) in enumerate(times):
            end = total if i == len(times) - 1 else times[i + 1][2]
            items = by_sec[k]
            dur = max(end - a0, 0.5) / len(items)
            segs += [media.Segment(abs_path(a), a.kind == "video_clip", dur) for a in items]
        return segs
    each = total / len(vis)
    return [media.Segment(abs_path(a), a.kind == "video_clip", each) for a in vis]


def h_assembly(s, p, st, actor):
    v = _voice(s, p)
    if v is None:
        raise AppError("Chưa có giọng đọc")
    total = round((v.duration_seconds or 0) + 0.6, 3)
    mus = assets(s, p, ("music",))
    subs = assets(s, p, "subtitle")
    burn = bool((p.options or {}).get("burn_captions")) and subs
    d = ensure_dirs(p)
    n = len(assets(s, p, "render", active_only=False)) + 1
    out = d["renders"] / f"render_v{n}.mp4"
    res = media.SHORT_RES if p.format == SHORT else media.LONG_RES
    media.assemble(out, _segments(s, p, total), abs_path(v), abs_path(mus[0]) if mus else None, res,
                   subtitles=abs_path(subs[-1]) if burn else None)
    for old in assets(s, p, "render"):
        old.active = False
    used = [v.id] + [a.id for a in assets(s, p, ("image", "video_clip"))] + ([mus[0].id] if mus else []) + ([subs[-1].id] if burn else [])
    a = _register(s, p, out, "render", origin="generated_local", license="own render",
                  provenance={"engine": "ffmpeg", "inputs": used, "script_revision": p.script["revision"],
                              "burned_captions": bool(burn), "resolution": f"{res[0]}x{res[1]}"})
    _set(st, "done", detail={"asset_id": a.id, "duration": a.duration_seconds, "render_version": n,
                             "burned_captions": bool(burn), "inputs": used})


def h_thumbnail(s, p, st, actor):
    mine = assets(s, p, "thumbnail")
    user = [a for a in mine if a.origin != "generated_local"]
    if user:
        _set(st, "done", provider="imported", detail={"asset_id": user[-1].id})
        return
    imgs = [a for a in assets(s, p, "image") if not (a.provenance or {}).get("placeholder")]   # never a text card
    d = ensure_dirs(p)
    n = len(assets(s, p, "thumbnail", active_only=False)) + 1
    out = d["assets"] / f"thumbnail_v{n}.jpg"
    media.thumbnail(out, abs_path(imgs[0]) if imgs else None, p.title)
    for old in mine:
        old.active = False
    a = _register(s, p, out, "thumbnail", origin="generated_local", license="own (generated from your visuals)",
                  provenance={"base_asset_id": imgs[0].id if imgs else None, "rule": "≤ 6 words, accent bar, no placeholder cards"})
    _set(st, "done", provider="local_template", detail={"asset_id": a.id})


def _fmt_ts(t: float) -> str:
    t = int(t)
    return f"{t // 60}:{t % 60:02d}" if t < 3600 else f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"


def image_credits(s, p) -> list[str]:
    out = []
    for a in assets(s, p, ("image", "video_clip")):
        st_ = (a.provenance or {}).get("stock")
        if not st_:
            continue
        c = "NASA" if st_["provider"] == "nasa" else f"{st_.get('author') or 'Pexels'} / Pexels"
        if c not in out:
            out.append(c)
    return out


def build_seo(s, p) -> dict:
    b = p.brief or {}
    kws = [k for k in [b.get("primary_keyword")] + (b.get("secondary_keywords") or []) if k and k.get("phrase")]
    tags, total = [], 0
    for k in kws:
        ph = k["phrase"].lstrip("#")
        if ph and ph not in tags and total + len(ph) + 1 <= 500 and k.get("status") != "failed":
            tags.append(ph)
            total += len(ph) + 1
    hashtags = ["#" + k["phrase"].lstrip("#").replace(" ", "") for k in kws if k.get("kind") == "hashtag" and k.get("status") == "passed"][:3]
    times, mode = section_times(s, p)
    secs = p.script["sections"]
    hook = (media.split_sentences(secs[0]["text"]) or [""])[0] if secs else ""
    summary = (media.split_sentences(secs[1]["text"]) or [""])[0] if len(secs) > 1 else ""
    lines = [hook, summary, ""] if summary else [hook, ""]
    chapters = []
    if p.format == LONG and len(times) >= 3:
        chapters = [{"t": 0.0 if i == 0 else a, "label": next(x["label"] for x in secs if x["key"] == k)}
                    for i, (k, _, a, _b) in enumerate(times)]
        merged = []
        for c in chapters:
            if merged and c["t"] - merged[-1]["t"] < 10:
                continue
            merged.append(c)
        chapters = merged if len(merged) >= 3 else []
        if chapters:
            lines += [_t(p.language, "Nội dung:", "Chapters:")] + [f"{_fmt_ts(c['t'])} {c['label']}" for c in chapters] + [""]
    credits = image_credits(s, p)
    if p.sources:
        lines += [_t(p.language, "Nguồn:", "Sources:")] + [f"- {x.get('title') or x['url']}: {x['url']}" for x in p.sources] + [""]
    if credits:
        lines += [_t(p.language, "Hình ảnh: ", "Images: ") + ", ".join(credits), ""]
    if hashtags:
        lines.append(" ".join(hashtags))
    desc = "\n".join(lines).strip()[:5000]
    return {"title": p.title[:100], "description": desc, "tags": tags, "hashtags": hashtags, "chapters": chapters,
            "chapter_timing": mode, "category_id": "27", "language": p.language, "kind": "template_from_evidence"}


def seo_effective(p: ProductionProject) -> dict:
    gen = (p.seo or {}).get("generated") or {}
    user = (p.seo or {}).get("user") or {}
    return {**gen, **{k: v for k, v in user.items() if v not in (None, "", [])}}


def h_seo(s, p, st, actor):
    p.seo = {**(p.seo or {}), "generated": build_seo(s, p)}
    eff = seo_effective(p)
    _set(st, "done", detail={"title_chars": len(eff["title"]), "tags": len(eff["tags"]), "chapters": len(eff["chapters"])})


# ------------------------------------------------------------------------------------------- QA
def _chk(key: str, label: str, status: str, detail: str) -> dict:
    return {"key": key, "label": label, "status": status, "detail": detail}


def qa_technical(s, p) -> list[dict]:
    vi = _vi(p.language)
    r = s.get(ProductionAsset, stage(p, "assembly").detail.get("asset_id"))
    checks = []
    if r is None or not abs_path(r).exists():
        return [_chk("render_exists", "File video", "fail", "Không tìm thấy file dựng" if vi else "Render missing")]
    path = abs_path(r)
    sha_ok = media.sha256_file(path) == r.sha256
    checks.append(_chk("integrity", "Toàn vẹn file (sha256)" if vi else "File integrity (sha256)", "pass" if sha_ok else "fail", r.sha256[:16]))
    pr = media.probe(path)
    errs = media.decode_errors(path)
    checks.append(_chk("decode", "Giải mã toàn bộ" if vi else "Full decode", "pass" if pr.ok and not errs else "fail",
                       "; ".join(errs[:3]) or "OK"))
    want = media.SHORT_RES if p.format == SHORT else media.LONG_RES
    checks.append(_chk("resolution", "Độ phân giải & tỷ lệ" if vi else "Resolution & aspect",
                       "pass" if (pr.width, pr.height) == want else "fail", f"{pr.width}x{pr.height} (cần {want[0]}x{want[1]})"))
    dur = pr.duration or 0
    if p.format == SHORT:
        st_ = "pass" if dur <= 60 else ("warn" if dur <= 180 else "fail")
        det = f"{dur:.1f}s (Shorts ≤ 60s khuyến nghị, tối đa 180s)" if vi else f"{dur:.1f}s (≤ 60 s recommended, max 180 s)"
    else:
        st_ = "pass" if dur >= 60 else "warn"
        det = f"{dur:.1f}s"
    checks.append(_chk("duration", "Thời lượng" if vi else "Duration", st_, det))
    checks.append(_chk("audio_stream", "Có âm thanh" if vi else "Audio present", "pass" if pr.has_audio else "fail",
                       pr.audio_codec or "—"))
    if pr.has_audio:
        ld = media.loudness(path)
        i, tp = ld["integrated_lufs"], ld["true_peak_dbtp"]
        checks.append(_chk("loudness", "Độ to (LUFS)" if vi else "Loudness (LUFS)",
                           "pass" if i is not None and -18 <= i <= -11 else "warn", f"{i} LUFS (mục tiêu −14)"))
        checks.append(_chk("true_peak", "Đỉnh âm (dBTP)" if vi else "True peak (dBTP)",
                           "pass" if tp is None or tp <= -1.0 else "warn", f"{tp} dBTP (≤ −1)"))
    blacks = media.black_intervals(path)
    black_total = sum(b - a for a, b in blacks)
    checks.append(_chk("black_frames", "Khung hình đen" if vi else "Black frames",
                       "pass" if black_total < 1.0 else ("warn" if black_total < max(2.0, dur * 0.1) else "fail"),
                       f"{black_total:.1f}s đen trong {len(blacks)} đoạn" if vi else f"{black_total:.1f}s black in {len(blacks)} runs"))
    subs = assets(s, p, "subtitle")
    sub_ok = bool(subs) and abs_path(subs[-1]).exists() and abs_path(subs[-1]).stat().st_size > 0
    checks.append(_chk("subtitles", "Phụ đề" if vi else "Subtitles", "pass" if sub_ok else "fail",
                       (subs[-1].provenance or {}).get("timing", "") if subs else "—"))
    missing = [a.filename for a in s.scalars(select(ProductionAsset).where(ProductionAsset.id.in_(
        (r.provenance or {}).get("inputs", [])))) if not abs_path(a).exists() or media.sha256_file(abs_path(a)) != a.sha256]
    checks.append(_chk("inputs_intact", "Tài nguyên đầu vào còn nguyên" if vi else "Input media intact",
                       "pass" if not missing else "fail", ", ".join(missing) or "OK"))
    th = assets(s, p, "thumbnail")
    if th:
        tp_ = media.probe(abs_path(th[-1]))
        ok = (tp_.width, tp_.height) == (1280, 720) and th[-1].size_bytes <= 2 * 1024 * 1024
        checks.append(_chk("thumbnail", "Thumbnail 1280×720 ≤ 2MB", "pass" if ok else "warn",
                           f"{tp_.width}x{tp_.height}, {th[-1].size_bytes // 1024} KB"))
    else:
        checks.append(_chk("thumbnail", "Thumbnail", "fail" if p.format == LONG else "warn", "—"))
    return checks


SUPERLATIVE = re.compile(r"\d|nhất|duy nhất|đầu tiên|largest|biggest|first|only|most|fastest|oldest", re.I)


def _norm_sent(x: str) -> str:
    x = unicodedata.normalize("NFC", x.lower())
    return re.sub(r"[^\w\s]", "", x).strip()


def qa_editorial(s, p) -> list[dict]:
    vi = _vi(p.language)
    sc = p.script or {}
    text = script_text(p)
    checks = [_chk("placeholders", "Không còn chỗ [VIẾT]" if vi else "No [WRITE] placeholders",
                   "fail" if has_placeholders(sc) else "pass", "")]
    n_src = len(p.sources or [])
    checks.append(_chk("sources", "Có nguồn" if vi else "Sources", "fail" if n_src == 0 else ("warn" if n_src < 2 else "pass"),
                       f"{n_src} nguồn" if vi else f"{n_src} sources"))
    title = seo_effective(p).get("title") or p.title
    checks.append(_chk("title_length", "Độ dài tiêu đề" if vi else "Title length",
                       "fail" if len(title) > 100 else ("warn" if len(title) > 70 else "pass"), f"{len(title)}/100"))
    refs = [(r.get("title") or "").strip().lower() for r in (p.brief or {}).get("competitor_refs", [])]
    checks.append(_chk("title_original", "Tiêu đề không trùng đối thủ" if vi else "Title not copied",
                       "fail" if title.strip().lower() in refs else "pass", ""))
    hook = sc.get("sections", [{}])[0].get("text", "") if sc.get("sections") else ""
    hw = len(hook.split())
    limit = 25 if p.format == SHORT else 60
    checks.append(_chk("hook", "Hook ngắn gọn" if vi else "Hook is tight", "pass" if 0 < hw <= limit else "warn",
                       f"{hw} chữ (≤ {limit})" if vi else f"{hw} words (≤ {limit})"))
    sents = [_norm_sent(x) for x in media.split_sentences(text)]
    dup = len(sents) - len(set(x for x in sents if x))
    checks.append(_chk("repetition", "Lặp câu" if vi else "Repeated sentences", "pass" if dup == 0 else "warn", str(dup)))
    claims = sum(1 for x in media.split_sentences(text) if SUPERLATIVE.search(x))
    checks.append(_chk("claims_sourced", "Số liệu/khẳng định có nguồn" if vi else "Claims have sources",
                       "warn" if claims and n_src < 2 else "pass",
                       f"{claims} câu chứa số liệu/khẳng định mạnh, {n_src} nguồn" if vi else f"{claims} claim sentences, {n_src} sources"))
    v = _voice(s, p)
    target = sum(o["target_seconds"] for o in p.outline or []) or 1
    actual = (v.duration_seconds if v else None) or len(text.split()) / 2.5
    dev = abs(actual - target) / target
    checks.append(_chk("pacing", "Thời lượng so với mục tiêu" if vi else "Length vs target",
                       "pass" if dev <= 0.4 else "warn", f"{actual:.0f}s / {target:.0f}s"))
    c = (p.confirmations or {}).get("fact_check")
    checks.append(_chk("fact_check_confirmed", "Bạn đã fact-check" if vi else "You fact-checked",
                       "pass" if c and c.get("revision") == sc.get("revision") else "pending",
                       f"{c['by']} · {c['at'][:16]}" if c else ""))
    return checks


def qa_rights(s, p) -> list[dict]:
    vi = _vi(p.language)
    r = s.get(ProductionAsset, stage(p, "assembly").detail.get("asset_id"))
    used = list(s.scalars(select(ProductionAsset).where(ProductionAsset.id.in_((r.provenance or {}).get("inputs", []))))) if r else []
    checks = []
    no_lic_music = [a.filename for a in used if a.kind in ("music", "sfx") and not a.license]
    checks.append(_chk("music_license", "Nhạc có giấy phép" if vi else "Music licensed", "fail" if no_lic_music else "pass",
                       ", ".join(no_lic_music) or ("không dùng nhạc" if vi and not any(a.kind == "music" for a in used) else "OK")))
    no_lic = [a.filename for a in used if a.kind in ("image", "video_clip", "voiceover") and not a.license]
    checks.append(_chk("asset_provenance", "Nguồn gốc hình/giọng được ghi" if vi else "Asset provenance recorded",
                       "warn" if no_lic else "pass", ", ".join(no_lic[:5]) or "OK"))
    yt = [a.filename for a in used if re.search(r"youtube\.com|youtu\.be|ytimg", str(a.provenance) or "")]
    checks.append(_chk("no_competitor_media", "Không dùng media của kênh khác" if vi else "No competitor media",
                       "fail" if yt else "pass", ", ".join(yt) or "OK"))
    ai = [a.filename for a in used if a.ai_generated]
    disclose = bool((p.options or {}).get("synthetic_disclosure", bool(ai)))
    checks.append(_chk("synthetic_disclosure", "Khai báo nội dung tổng hợp/AI" if vi else "Synthetic media disclosure",
                       "warn" if ai and not disclose else "pass",
                       (f"{len(ai)} tài nguyên AI/giọng máy → sẽ bật khai báo" if disclose else f"{len(ai)} tài nguyên AI nhưng tắt khai báo")
                       if ai else ("không có tài nguyên AI" if vi else "no AI assets")))
    c = (p.confirmations or {}).get("rights")
    checks.append(_chk("rights_confirmed", "Bạn xác nhận bản quyền & nguyên tắc cộng đồng" if vi else "You confirmed rights & guidelines",
                       "pass" if c and c.get("render_asset_id") == (r.id if r else None) else "pending",
                       f"{c['by']} · {c['at'][:16]}" if c else ""))
    return checks


def _qa_stage(kind: str, fn: Callable, confirm_key: str | None, task_title: tuple[str, str], task_text: tuple[str, str]):
    def handler(s, p, st, actor):
        checks = fn(s, p)
        hard_fail = any(c["status"] == "fail" for c in checks)
        pending = any(c["status"] == "pending" for c in checks)
        render_id = stage(p, "assembly").detail.get("asset_id")
        run = ProductionQaRun(workspace_id=p.workspace_id, project_id=p.id, kind=kind, passed=not hard_fail and not pending,
                              checks=checks, render_asset_id=render_id, script_revision=(p.script or {}).get("revision"))
        s.add(run)
        s.flush()
        summary = {"qa_run_id": run.id, "fail": sum(c["status"] == "fail" for c in checks),
                   "warn": sum(c["status"] == "warn" for c in checks)}
        if hard_fail:
            _set(st, "failed", detail=summary, error=_t(p.language, "QA không đạt: ", "QA failed: ")
                 + ", ".join(c["label"] for c in checks if c["status"] == "fail"))
        elif pending and confirm_key:
            _task(s, p, kind, _t(p.language, *task_title), _t(p.language, *task_text), tool="manual",
                  expected={"kind": "confirmation", "key": confirm_key})
            _set(st, "waiting_for_manual_action", detail=summary)
        else:
            if confirm_key:
                _close_tasks(s, p, kind, actor, "confirmed")
            _set(st, "done", detail=summary)
    return handler


h_qa_technical = _qa_stage("qa_technical", qa_technical, None, ("", ""), ("", ""))
h_qa_editorial = _qa_stage("qa_editorial", qa_editorial, "fact_check",
                           ("Xác nhận đã fact-check kịch bản", "Confirm you fact-checked the script"),
                           ("Đọc lại kịch bản với các nguồn đã thêm. Khi chắc chắn mọi số liệu/khẳng định đúng, bấm xác nhận. "
                            "App không tự kiểm chứng sự thật khi chưa có AI.",
                            "Re-read the script against your sources. Confirm only when every fact/claim is correct. "
                            "The app cannot verify facts without AI."))
h_qa_rights = _qa_stage("qa_rights", qa_rights, "rights",
                        ("Xác nhận bản quyền & nguyên tắc cộng đồng", "Confirm rights & community guidelines"),
                        ("Xem lại video đã dựng: mọi hình, giọng, nhạc là của bạn hoặc có giấy phép; không có nội dung "
                         "vi phạm nguyên tắc cộng đồng; khai báo nội dung AI nếu cần.",
                         "Review the render: every image, voice and track is yours or licensed; nothing breaks community "
                         "guidelines; AI content is disclosed when required."))


def h_package(s, p, st, actor):
    r = s.get(ProductionAsset, stage(p, "assembly").detail.get("asset_id"))
    th = assets(s, p, "thumbnail")
    seo = seo_effective(p)
    idea = _idea(s, p)
    ai_used = any(a.ai_generated for a in s.scalars(select(ProductionAsset).where(
        ProductionAsset.id.in_((r.provenance or {}).get("inputs", [])))))
    disclose = bool((p.options or {}).get("synthetic_disclosure", ai_used))
    evidence = [x["url"] for x in (idea.competitor_refs if idea else []) if x.get("url")] + [x["url"] for x in p.sources or []]
    warnings = []
    for run_id in (stage(p, k).detail.get("qa_run_id") for k in ("qa_technical", "qa_editorial", "qa_rights")):
        run = s.get(ProductionQaRun, run_id) if run_id else None
        warnings += [f"{run.kind}: {c['label']} — {c['detail']}" for c in (run.checks if run else []) if c["status"] == "warn"]
    if p.package_id is None:
        pkg = pk.create_package(s, workspace_id=p.workspace_id, working_title=p.title, content_format=p.format, actor=actor)
        p.package_id = pkg.id
        s.flush()
    pkg = s.get(VideoPackage, p.package_id)
    data = pk.VersionInput(title=seo["title"][:100], description=seo["description"], tags=seo["tags"],
                           category_id=seo.get("category_id"), language=p.language,
                           video_asset_ref=r.rel_path, video_asset_sha256=r.sha256,
                           thumbnail_asset_ref=th[-1].rel_path if th else None, thumbnail_asset_sha256=th[-1].sha256 if th else None,
                           synthetic_media_disclosure=disclose, evidence_links=evidence)
    try:
        ver = pk.add_version(s, workspace_id=p.workspace_id, package_id=pkg.id, data=data, actor=actor)
    except Conflict as e:
        if e.code != "no_change":
            raise
        ver = pkg.current_version
    s.refresh(pkg)
    if pkg.state == PackageState.approval_expired:
        pk.transition(s, workspace_id=p.workspace_id, package_id=pkg.id, to=PackageState.production_in_progress, actor=actor)
        s.refresh(pkg)
    if pkg.state == PackageState.production_in_progress:
        pk.record_qa(s, workspace_id=p.workspace_id, package_id=pkg.id, passed=True, warnings=warnings, actor=actor)
        s.refresh(pkg)
    if pkg.state == PackageState.qa_passed:
        pk.submit_for_approval(s, workspace_id=p.workspace_id, package_id=pkg.id, actor=actor)
        s.refresh(pkg)
    _set(st, "done", detail={"package_id": pkg.id, "version_id": ver.id if ver else None,
                             "version_number": ver.version_number if ver else None,
                             "content_hash": ver.content_hash if ver else None, "package_state": pkg.state.value,
                             "warnings": len(warnings)})


HANDLERS: dict[str, Callable] = {
    "topic": h_topic, "research": h_research, "outline": h_outline, "script": h_script, "shotlist": h_shotlist,
    "voiceover": h_voiceover, "visuals": h_visuals, "music": h_music, "captions": h_captions, "assembly": h_assembly,
    "thumbnail": h_thumbnail, "seo": h_seo, "qa_technical": h_qa_technical, "qa_editorial": h_qa_editorial,
    "qa_rights": h_qa_rights, "package": h_package,
}


# ------------------------------------------------------------------------------------------- user actions
def save_script(s: Session, ws_id: int, pid: int, sections: list[dict], ready: bool, actor: str) -> ProductionProject:
    p = get_scoped(s, ProductionProject, pid, ws_id)
    if not p.script:
        raise Conflict("Chưa có khung kịch bản", code="no_script")
    keys = [x["key"] for x in p.script["sections"]]
    new = {x["key"]: (x.get("text") or "").strip() for x in sections}
    if set(new) - set(keys):
        raise ValidationFailed("Phần kịch bản không thuộc dàn ý", code="unknown_section")
    secs = [{**x, "text": new.get(x["key"], x["text"])} for x in p.script["sections"]]
    changed = [x["text"] for x in secs] != [x["text"] for x in p.script["sections"]]
    if ready and any(PLACEHOLDER.search(x["text"]) or not x["text"] for x in secs):
        raise ValidationFailed("Kịch bản còn chỗ [VIẾT] hoặc phần trống", code="script_incomplete")
    rev = p.script["revision"] + (1 if changed else 0)
    p.script = {**p.script, "sections": secs, "revision": rev, "status": "ready" if ready else "draft",
                "generated": "user", "updated_by": actor, "updated_at": _now().isoformat()}
    if changed or not ready:
        invalidate(s, p, {"script"}, f"script revision {rev}")
        p.confirmations = {k: v for k, v in (p.confirmations or {}).items() if k != "fact_check"}
    s.commit()
    return advance(s, ws_id, pid, actor)


def add_source(s: Session, ws_id: int, pid: int, url: str, title: str | None, note: str | None, actor: str) -> ProductionProject:
    p = get_scoped(s, ProductionProject, pid, ws_id)
    if not re.match(r"^https?://", url.strip()):
        raise ValidationFailed("Nguồn phải là URL http(s)", code="bad_url")
    if re.search(r"youtube\.com|youtu\.be", url):
        raise ValidationFailed("Video YouTube (của đối thủ) không phải là nguồn kiểm chứng", code="youtube_not_a_source")
    if any(x["url"] == url.strip() for x in p.sources or []):
        return p
    p.sources = [*(p.sources or []), {"url": url.strip(), "title": (title or "").strip() or None, "note": note,
                                      "added_by": actor, "added_at": _now().isoformat()}]
    invalidate(s, p, {"research"}, "sources changed")
    s.commit()
    return advance(s, ws_id, pid, actor)


def remove_source(s: Session, ws_id: int, pid: int, index: int, actor: str) -> ProductionProject:
    p = get_scoped(s, ProductionProject, pid, ws_id)
    src = list(p.sources or [])
    if not 0 <= index < len(src):
        raise ValidationFailed("Không có nguồn này", code="bad_index")
    src.pop(index)
    p.sources = src
    invalidate(s, p, {"research"}, "sources changed")
    s.commit()
    return advance(s, ws_id, pid, actor)


def confirm(s: Session, ws_id: int, pid: int, key: str, actor: str) -> ProductionProject:
    p = get_scoped(s, ProductionProject, pid, ws_id)
    if key not in ("fact_check", "rights"):
        raise ValidationFailed("Không rõ loại xác nhận", code="bad_key")
    pk._assert_actor(actor)  # system/scheduler/AI can never confirm
    entry = {"by": actor, "at": _now().isoformat(), "revision": (p.script or {}).get("revision")}
    if key == "rights":
        entry["render_asset_id"] = stage(p, "assembly").detail.get("asset_id")
        if not entry["render_asset_id"]:
            raise Conflict("Chưa có video dựng để xác nhận", code="no_render")
    p.confirmations = {**(p.confirmations or {}), key: entry}
    st = stage(p, "qa_editorial" if key == "fact_check" else "qa_rights")
    if st.status in ("waiting_for_manual_action", "failed", "done"):
        invalidate(s, p, {st.key}, f"{key} confirmed")
    s.commit()
    return advance(s, ws_id, pid, actor)


def update_seo(s: Session, ws_id: int, pid: int, user: dict, actor: str) -> ProductionProject:
    p = get_scoped(s, ProductionProject, pid, ws_id)
    allowed = {"title", "description", "tags"}
    if set(user) - allowed:
        raise ValidationFailed("Chỉ sửa được title, description, tags", code="invalid_field")
    if len(user.get("title") or "") > 100:
        raise ValidationFailed("Tiêu đề tối đa 100 ký tự", code="too_long")
    if len(",".join(user.get("tags") or [])) > 500:
        raise ValidationFailed("Tags tối đa 500 ký tự", code="too_long")
    p.seo = {**(p.seo or {}), "user": {**((p.seo or {}).get("user") or {}), **user}}
    invalidate(s, p, {"seo"}, "seo edited")
    s.commit()
    return advance(s, ws_id, pid, actor)


def set_options(s: Session, ws_id: int, pid: int, opts: dict, actor: str) -> ProductionProject:
    p = get_scoped(s, ProductionProject, pid, ws_id)
    allowed = {"burn_captions", "voice_provider", "synthetic_disclosure"}
    if set(opts) - allowed:
        raise ValidationFailed("Tuỳ chọn không hợp lệ", code="invalid_option")
    if "voice_provider" in opts and opts["voice_provider"] not in VOICE_PROVIDERS:
        raise ValidationFailed("voice_provider: auto | manual | espeak | elevenlabs", code="invalid_option")
    p.options = {**(p.options or {}), **opts}
    keys = set()
    if "burn_captions" in opts:
        keys.add("assembly")
    if "voice_provider" in opts:
        keys.add("voiceover")
    if "synthetic_disclosure" in opts:
        keys.add("qa_rights")
    invalidate(s, p, keys, "options changed")
    s.commit()
    return advance(s, ws_id, pid, actor)


def resolve_task(s: Session, ws_id: int, task_id: int, action: str, note: str | None, actor: str) -> ProductionProject:
    t = get_scoped(s, ProductionTask, task_id, ws_id)
    p = s.get(ProductionProject, t.project_id)
    if t.status != "open":
        raise Conflict("Việc này đã xử lý", code="task_closed")
    if action == "skip":
        if not t.expected.get("optional"):
            raise Conflict("Bước này bắt buộc, không thể bỏ qua", code="not_optional")
        t.status, t.resolved_by, t.resolved_at, t.resolution_note = "skipped", actor, _now(), note
        _set(stage(p, t.stage_key), "skipped", detail={"reason": note or "skipped by user"})
        s.commit()
        return advance(s, ws_id, p.id, actor)
    if action == "check":
        # re-validate: the stage handler decides (never marks done without the artifact)
        st = stage(p, t.stage_key)
        st.status = "pending"
        s.commit()
        return advance(s, ws_id, p.id, actor)
    raise ValidationFailed("action: check | skip", code="bad_action")


def cancel(s: Session, ws_id: int, pid: int, actor: str) -> ProductionProject:
    p = get_scoped(s, ProductionProject, pid, ws_id)
    p.status = "cancelled"
    for t in s.scalars(select(ProductionTask).where(ProductionTask.project_id == p.id, ProductionTask.status == "open")):
        t.status = "cancelled"
    s.commit()
    return p


# ------------------------------------------------------------------------------------------- assets
def _register(s: Session, p: ProductionProject, path: Path, kind: str, *, origin: str, license: str | None = None,
              ai_generated: bool = False, provenance: dict | None = None, position: int = 0) -> ProductionAsset:
    pr = media.probe(path) if kind != "subtitle" else media.Probe(True)
    a = ProductionAsset(workspace_id=p.workspace_id, project_id=p.id, kind=kind, filename=path.name, rel_path=_rel(path),
                        sha256=media.sha256_file(path), size_bytes=path.stat().st_size,
                        duration_seconds=round(pr.duration, 3) if pr.duration else None, width=pr.width, height=pr.height,
                        origin=origin, license=license, ai_generated=ai_generated, provenance=provenance or {},
                        position=position)
    s.add(a)
    s.flush()
    return a


IMPORT_KIND = {"voiceover": "voiceover", "visuals": None, "music": "music", "thumbnail": "thumbnail"}


def _classify(sub: str | None, path: Path) -> str | None:
    k = media.kind_for(path)
    if sub == "visuals":
        return k if k in ("image", "video_clip") else None
    if sub in ("voiceover", "music"):
        return IMPORT_KIND[sub] if k == "audio" else None
    if sub == "thumbnail":
        return "thumbnail" if k == "image" else None
    return {"image": "image", "video_clip": "video_clip", "audio": "voiceover"}.get(k)


def import_file(s: Session, p: ProductionProject, src: Path, sub: str | None, *, origin: str = "imported_manual",
                license: str | None = None, ai_generated: bool = False, note: str | None = None,
                section_key: str | None = None, extra: dict | None = None) -> ProductionAsset | None:
    kind = _classify(sub, src)
    if kind is None:
        return None
    sha = media.sha256_file(src)
    dup = s.scalar(select(ProductionAsset).where(ProductionAsset.project_id == p.id, ProductionAsset.sha256 == sha,
                                                 ProductionAsset.active.is_(True)))
    if dup:
        return None
    if kind != "thumbnail" and media.kind_for(src) in ("image", "video_clip", "audio"):
        pr = media.probe(src)
        if not pr.ok:
            raise ValidationFailed(f"File hỏng hoặc không đọc được: {src.name}", code="bad_media")
    d = ensure_dirs(p)
    dest = d["assets"] / f"{datetime.now(UTC):%Y%m%d%H%M%S%f}_{re.sub(r'[^A-Za-z0-9._-]', '_', src.name)[-120:]}"
    shutil.copy2(src, dest)
    m = re.match(r"^s(\d+)[_-]", src.name, re.I)
    pos = int(m.group(1)) if m else 1000 + len(assets(s, p, kind, active_only=False))
    prov = {"original_filename": src.name, "imported_from": sub or "upload", "note": note}
    if m and p.script and 0 < pos <= len(p.script.get("sections", [])):
        prov["section_key"] = p.script["sections"][pos - 1]["key"]
    keys = [x["key"] for x in (p.script or {}).get("sections", [])]
    if section_key and section_key in keys:
        prov["section_key"] = section_key
        pos = keys.index(section_key) + 1
    if extra:
        prov.update(extra)
    if kind in ("voiceover", "thumbnail"):
        for old in assets(s, p, kind):
            old.active = False
    return _register(s, p, dest, kind, origin=origin, license=license, ai_generated=ai_generated, provenance=prov, position=pos)


def _after_import(s: Session, p: ProductionProject, kinds: set[str], actor: str) -> None:
    keys = set()
    if "voiceover" in kinds:
        keys |= {"voiceover"}
    if kinds & {"image", "video_clip"}:
        keys |= {"visuals", "thumbnail"}
    if "music" in kinds:
        keys |= {"music"}
    if "thumbnail" in kinds:
        keys |= {"thumbnail"}
    for k in keys:
        st = stage(p, k)
        if st.status == "skipped":
            st.status = "pending"
    invalidate(s, p, keys, "new assets imported")


def scan_inbox(s: Session, ws_id: int, pid: int, actor: str) -> dict:
    """Drop-folder import: inbox/{voiceover,visuals,music,thumbnail}/ (files at inbox/ root are classified by type).
    Imported files are moved to inbox/_imported so they are never imported twice."""
    p = get_scoped(s, ProductionProject, pid, ws_id)
    d = ensure_dirs(p)
    done_dir = d["inbox"] / "_imported"
    done_dir.mkdir(exist_ok=True)
    imported, skipped = [], []
    for f in sorted(d["inbox"].rglob("*")):
        if not f.is_file() or "_imported" in f.parts or f.name.startswith("."):
            continue
        sub = f.parent.name if f.parent != d["inbox"] else None
        try:
            a = import_file(s, p, f, sub)
        except ValidationFailed as e:
            skipped.append({"file": f.name, "reason": e.message})
            continue
        if a is None:
            skipped.append({"file": f.name, "reason": "unsupported type or duplicate"})
        else:
            imported.append({"file": f.name, "kind": a.kind, "asset_id": a.id})
        shutil.move(str(f), str(done_dir / f"{datetime.now(UTC):%Y%m%d%H%M%S%f}_{f.name}"))
    if imported:
        _after_import(s, p, {x["kind"] for x in imported}, actor)
    s.commit()
    if imported and p.status != "cancelled":
        advance(s, ws_id, pid, actor)
    return {"imported": imported, "skipped": skipped, "inbox": str(d["inbox"])}


def upload(s: Session, ws_id: int, pid: int, tmp: Path, filename: str, sub: str, license: str | None,
           ai_generated: bool, note: str | None, actor: str) -> ProductionAsset:
    p = get_scoped(s, ProductionProject, pid, ws_id)
    named = tmp.with_name(Path(filename).name)
    tmp.rename(named)
    try:
        a = import_file(s, p, named, sub, origin="ai_tool_manual" if ai_generated else "imported_manual",
                        license=license, ai_generated=ai_generated, note=note)
    finally:
        named.unlink(missing_ok=True)
    if a is None:
        raise ValidationFailed("Loại file không hợp lệ cho mục này hoặc file đã có", code="unsupported_or_duplicate")
    _after_import(s, p, {a.kind}, actor)
    s.commit()
    advance(s, ws_id, pid, actor)
    return a


def update_asset(s: Session, ws_id: int, aid: int, fields: dict, actor: str) -> ProductionAsset:
    a = get_scoped(s, ProductionAsset, aid, ws_id)
    p = s.get(ProductionProject, a.project_id)
    allowed = {"license", "ai_generated", "active", "position"}
    if set(fields) - allowed:
        raise ValidationFailed("Chỉ sửa license, ai_generated, active, position", code="invalid_field")
    for k, v in fields.items():
        setattr(a, k, v)
    a.provenance = {**(a.provenance or {}), "edited_by": actor, "edited_at": _now().isoformat()}
    keys = {"qa_rights"} if set(fields) <= {"license", "ai_generated"} else {
        "voiceover" if a.kind == "voiceover" else "visuals" if a.kind in ("image", "video_clip") else
        "music" if a.kind in ("music", "sfx") else "thumbnail"}
    if keys != {"qa_rights"}:
        for k in keys:
            if stage(p, k).status == "skipped":
                stage(p, k).status = "pending"
    invalidate(s, p, keys, "asset edited")
    s.commit()
    advance(s, ws_id, p.id, actor)
    return a


# ------------------------------------------------------------------------------------------- stock libraries
def stock_search(s: Session, ws_id: int, pid: int, provider: str, q: str, kind: str, page: int) -> dict:
    from app.integrations import stock_media
    p = get_scoped(s, ProductionProject, pid, ws_id)
    q = (q or "").strip()
    if not q:
        raise ValidationFailed("Nhập từ khoá tìm ảnh", code="empty_query")
    orientation = "portrait" if p.format == SHORT else "landscape"
    items = stock_media.get_provider(provider).search(q[:100], kind=kind, page=max(1, page), orientation=orientation)
    used = {((a.provenance or {}).get("stock") or {}).get("key") for a in assets(s, p, ("image", "video_clip"))}
    return {"provider": provider, "query": q, "kind": kind, "page": page,
            "items": [{**i.public(), "already_used": f"{i.provider}:{i.id}" in used} for i in items],
            "note": _t(p.language, "NASA tìm tốt nhất bằng tiếng Anh (vd. “black hole”, “moon surface”).",
                       "NASA works best with English queries.") if provider == "nasa" else None}


def stock_import(s: Session, ws_id: int, pid: int, provider: str, item_id: str, kind: str, section_key: str | None,
                 actor: str) -> ProductionAsset:
    import tempfile
    from app.integrations import stock_media
    p = get_scoped(s, ProductionProject, pid, ws_id)
    item = stock_media.get_provider(provider).resolve(item_id, kind)     # re-resolved server-side by id
    if not item.download_url:
        raise ValidationFailed("Không có file tải về", code="no_download")
    ext = ".mp4" if item.kind == "video" else (Path(item.download_url.split("?")[0]).suffix.lower() or ".jpg")
    d = ensure_dirs(p)
    tmpdir = Path(tempfile.mkdtemp(dir=d["base"]))
    try:
        f = stock_media.download(item.download_url, tmpdir / f"{provider}_{re.sub(r'[^A-Za-z0-9._-]', '_', item.id)[:80]}{ext}")
        a = import_file(s, p, f, "visuals", origin="stock_library", license=item.license, section_key=section_key,
                        extra={"stock": {"key": f"{item.provider}:{item.id}", "provider": item.provider, "id": item.id,
                                         "title": item.title, "author": item.author, "source_url": item.source_url,
                                         "downloaded_from": item.download_url, "warnings": item.warnings,
                                         "imported_by": actor, "imported_at": _now().isoformat()}})
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    if a is None:
        raise Conflict("Ảnh/video này đã có trong dự án", code="duplicate")
    _after_import(s, p, {a.kind}, actor)
    s.commit()
    advance(s, ws_id, pid, actor)
    return a


def on_voice_changed(s: Session, ws_id: int, actor: str) -> int:
    """A new channel voice applies to projects still in production (never silently to submitted ones)."""
    ids = []
    for p in s.scalars(select(ProductionProject).where(ProductionProject.workspace_id == ws_id,
                                                       ProductionProject.status.in_(("in_production", "waiting_manual", "qa_failed", "ready_for_approval")))):
        if stage(p, "voiceover").status in ("done", "waiting_for_manual_action", "failed"):
            invalidate(s, p, {"voiceover"}, "channel voice changed")
            ids.append(p.id)
    s.commit()
    for pid in ids:
        advance(s, ws_id, pid, actor)
    return len(ids)


def local_cards(s: Session, ws_id: int, pid: int, actor: str) -> ProductionProject:
    """Fill missing visuals with locally generated text cards (one per script section without a visual)."""
    p = get_scoped(s, ProductionProject, pid, ws_id)
    if not p.shotlist:
        raise Conflict("Cần shot list (kịch bản sẵn sàng) trước", code="no_shotlist")
    have = {(a.provenance or {}).get("section_key") for a in assets(s, p, ("image", "video_clip"))}
    d = ensure_dirs(p)
    res = media.SHORT_RES if p.format == SHORT else media.LONG_RES
    colors = ["0x1E3A8A", "0x0F766E", "0x7C2D12", "0x4C1D95", "0x1F2937", "0x9D174D", "0x065F46", "0x92400E"]
    made = 0
    for i, sh in enumerate(p.shotlist):
        if sh["section"] in have:
            continue
        sec = next(x for x in p.script["sections"] if x["key"] == sh["section"])
        line = (media.split_sentences(sec["text"]) or [sec["label"]])[0]
        out = d["assets"] / f"card_s{i + 1}_r{p.script['revision']}.png"
        media.text_card(out, line[:140], res, colors[i % len(colors)], subtitle=sec["label"])
        _register(s, p, out, "image", origin="generated_local", license="own (generated locally)",
                  provenance={"section_key": sh["section"], "tool": "ffmpeg drawtext", "placeholder": True}, position=i + 1)
        made += 1
    _after_import(s, p, {"image"}, actor)
    s.commit()
    return advance(s, ws_id, pid, actor)


# ------------------------------------------------------------------------------------------- output
def asset_out(a: ProductionAsset) -> dict:
    return {"id": a.id, "kind": a.kind, "filename": a.filename, "rel_path": a.rel_path, "sha256": a.sha256,
            "size_bytes": a.size_bytes, "duration_seconds": a.duration_seconds, "width": a.width, "height": a.height,
            "origin": a.origin, "license": a.license, "ai_generated": a.ai_generated, "provenance": a.provenance,
            "position": a.position, "active": a.active, "created_at": a.created_at.isoformat()}


def project_summary(p: ProductionProject) -> dict:
    return {"id": p.id, "workspace_id": p.workspace_id, "idea_id": p.idea_id, "title": p.title, "format": p.format,
            "language": p.language, "status": p.status, "planned_publish_date": p.planned_publish_date.isoformat() if p.planned_publish_date else None,
            "package_id": p.package_id, "progress": _progress(p), "updated_at": p.updated_at.isoformat()}


def project_out(s: Session, p: ProductionProject) -> dict:
    tasks = list(s.scalars(select(ProductionTask).where(ProductionTask.project_id == p.id).order_by(ProductionTask.id)))
    qa = {}
    for kind in ("qa_technical", "qa_editorial", "qa_rights"):
        run = s.scalar(select(ProductionQaRun).where(ProductionQaRun.project_id == p.id, ProductionQaRun.kind == kind)
                       .order_by(ProductionQaRun.id.desc()).limit(1))
        qa[kind] = None if run is None else {"id": run.id, "passed": run.passed, "checks": run.checks,
                                             "render_asset_id": run.render_asset_id, "script_revision": run.script_revision,
                                             "created_at": run.created_at.isoformat()}
    all_assets = list(s.scalars(select(ProductionAsset).where(ProductionAsset.project_id == p.id)
                                .order_by(ProductionAsset.kind, ProductionAsset.position, ProductionAsset.id)))
    pkg = s.get(VideoPackage, p.package_id) if p.package_id else None
    return {**project_summary(p), "brief": p.brief, "sources": p.sources, "outline": p.outline, "script": p.script,
            "shotlist": p.shotlist, "seo": {"generated": (p.seo or {}).get("generated"), "user": (p.seo or {}).get("user"),
                                            "effective": seo_effective(p) if (p.seo or {}).get("generated") else None},
            "confirmations": p.confirmations, "options": p.options, "template_id": p.template_id,
            "stages": [{"key": st.key, "label": STAGE_LABEL_VI[st.key], "mode": st.mode, "status": st.status,
                        "provider": st.provider, "detail": st.detail, "error": st.error, "deps": DEPS[st.key],
                        "finished_at": st.finished_at.isoformat() if st.finished_at else None} for st in p.stages],
            "tasks": [{"id": t.id, "stage_key": t.stage_key, "title": t.title, "tool": t.tool, "instructions": t.instructions,
                       "prompts": t.prompts, "expected": t.expected, "status": t.status, "resolution_note": t.resolution_note,
                       "resolved_by": t.resolved_by, "created_at": t.created_at.isoformat()} for t in tasks],
            "assets": [asset_out(a) for a in all_assets], "qa": qa,
            "inbox_path": str(project_dir(p) / "inbox"),
            "package": None if pkg is None else {"id": pkg.id, "state": pkg.state.value,
                                                 "version_number": pkg.current_version.version_number if pkg.current_version else None,
                                                 "content_hash": pkg.current_version.content_hash if pkg.current_version else None,
                                                 "target_channel_id": pkg.current_version.target_channel_id if pkg.current_version else None},
            "tools": media.tool_status(), "integrations": _integrations(s, p)}


def _integrations(s: Session, p: ProductionProject) -> dict:
    from app.integrations import elevenlabs
    from app.services import secrets
    v = ws_voice(s, p.workspace_id)
    return {"elevenlabs": elevenlabs.configured(), "pexels": bool(secrets.get("pexels_api_key")), "nasa": True,
            "voice": {"voice_id": v.get("voice_id"), "voice_name": v.get("voice_name"), "model_id": v.get("model_id")}}


def scan_all_inboxes(s: Session) -> int:
    """Scheduler hook: import dropped files for every active project."""
    n = 0
    for p in s.scalars(select(ProductionProject).where(ProductionProject.status.in_(ACTIVE_STATUSES))):
        inbox = project_dir(p) / "inbox"
        if inbox.exists() and any(f.is_file() and "_imported" not in f.parts for f in inbox.rglob("*")):
            n += len(scan_inbox(s, p.workspace_id, p.id, p.created_by or "local-desktop-user")["imported"])
    return n
