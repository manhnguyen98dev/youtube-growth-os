"""Milestone 5 — content planner and production pipeline (real FFmpeg, short media, no AI, no network)."""
import shutil
import subprocess
from pathlib import Path

import pytest

from app.config import get_settings
from app.services import media

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")
HAS_ESPEAK = shutil.which("espeak-ng") is not None

SCRIPT = {
    "hook": "Why do black holes not swallow everything?",
    "setup": "Most people imagine a cosmic vacuum cleaner. Gravity works differently.",
    "reveal": "From far away a black hole pulls like any star of the same mass. Only close orbits are dangerous.",
    "loop": "So next time, ask how close, not how big.",
}


def _idea(client, ws, fmt="short_candidate", title="Why black holes do not eat everything", dur=30):
    r = client.post(f"/api/workspaces/{ws}/content-ideas", json={"title": title, "format": fmt, "target_duration_seconds": dur})
    assert r.status_code in (200, 201), r.text
    return r.json()


def _produce(client, ws, **kw):
    idea = _idea(client, ws, **kw)
    r = client.post(f"/api/workspaces/{ws}/content-ideas/{idea['id']}/produce")
    assert r.status_code == 200, r.text
    return r.json()


def _st(p, key):
    return next(s for s in p["stages"] if s["key"] == key)


def _task(p, key):
    return next(t for t in p["tasks"] if t["stage_key"] == key and t["status"] == "open")


def _url(ws, pid, tail=""):
    return f"/api/workspaces/{ws}/production/{pid}{tail}"


def _ready_script(client, ws, p, texts=SCRIPT):
    secs = [{"key": s["key"], "text": texts.get(s["key"], "Short line.")} for s in p["script"]["sections"]]
    r = client.put(_url(ws, p["id"], "/script"), json={"sections": secs, "ready": True})
    assert r.status_code == 200, r.text
    return r.json()


def _wav(path: Path, seconds=3):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=220:duration={seconds}",
                    "-ar", "44100", str(path)], check=True)
    return path


def _png(path: Path, color="red", size="640x360"):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s={size}", "-frames:v", "1",
                    str(path)], check=True)
    return path


def test_new_project_creates_16_stages_template_and_honest_manual_tasks(client, two_workspaces):
    _, b = two_workspaces
    p = _produce(client, b)
    assert [s["key"] for s in p["stages"]][:4] == ["topic", "research", "outline", "script"] and len(p["stages"]) == 16
    assert _st(p, "topic")["status"] == "done" and _st(p, "outline")["status"] == "done"
    assert _st(p, "research")["status"] == "waiting_for_manual_action"
    assert _st(p, "script")["status"] == "waiting_for_manual_action"
    assert p["status"] == "waiting_manual"
    # the script is a template skeleton with explicit placeholders, never fake narration
    assert all("[WRITE:" in s["text"] for s in p["script"]["sections"])
    assert p["script"]["generated"] == "template_skeleton"
    assert [s["key"] for s in p["outline"]] == ["hook", "setup", "reveal", "loop"]
    assert abs(sum(s["target_seconds"] for s in p["outline"]) - 30) < 1
    assert {t["stage_key"] for t in p["tasks"]} == {"research", "script"}
    # no downstream stage ran
    assert all(_st(p, k)["status"] == "pending" for k in ("voiceover", "assembly", "package"))
    tpl = client.get(f"/api/workspaces/{b}/production-templates").json()
    assert {t["format"] for t in tpl} == {"short_candidate", "long_form_candidate"}
    assert all(t["references"] == [] or all(r["use"] == "pattern_only" for r in t["references"]) for t in tpl)
    # producing the same idea twice returns the same project
    again = client.post(f"/api/workspaces/{b}/content-ideas/{p['idea_id']}/produce").json()
    assert again["id"] == p["id"]


def test_script_and_source_validation(client, two_workspaces):
    _, b = two_workspaces
    p = _produce(client, b)
    secs = [{"key": s["key"], "text": s["text"]} for s in p["script"]["sections"]]
    r = client.put(_url(b, p["id"], "/script"), json={"sections": secs, "ready": True})
    assert r.status_code == 422 and r.json()["error"]["code"] == "script_incomplete"
    r = client.put(_url(b, p["id"], "/script"), json={"sections": [{"key": "nope", "text": "x"}]})
    assert r.status_code == 422
    r = client.post(_url(b, p["id"], "/sources"), json={"url": "https://www.youtube.com/watch?v=abc"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "youtube_not_a_source"
    r = client.post(_url(b, p["id"], "/sources"), json={"url": "ftp://x"})
    assert r.status_code == 422
    r = client.post(_url(b, p["id"], "/sources"), json={"url": "https://science.nasa.gov/universe/black-holes/", "title": "NASA"})
    p = r.json()
    assert _st(p, "research")["status"] == "done" and p["brief"]["topic"]
    p = _ready_script(client, b, p)
    assert p["script"]["revision"] == 2 and p["script"]["status"] == "ready"
    assert _st(p, "script")["status"] == "done" and _st(p, "shotlist")["status"] == "done"
    assert len(p["shotlist"]) == 4 and all(s["aspect_ratio"] == "9:16" and "no logos" in s["visual_prompt"] for s in p["shotlist"])
    # removing the only source sends research back to the human
    p = client.delete(_url(b, p["id"], "/sources/0")).json()
    assert _st(p, "research")["status"] == "waiting_for_manual_action"


def test_manual_voice_and_visual_tasks_when_no_provider(client, two_workspaces, tmp_path):
    _, b = two_workspaces
    p = _produce(client, b)
    client.post(_url(b, p["id"], "/sources"), json={"url": "https://esa.int/x"})
    client.patch(_url(b, p["id"], "/options"), json={"voice_provider": "manual"})
    p = _ready_script(client, b, client.get(_url(b, p["id"])).json())
    v = _st(p, "voiceover")
    assert v["status"] == "waiting_for_manual_action" and v["provider"] == "manual"
    t = _task(p, "voiceover")
    assert "ElevenLabs" in t["instructions"] and len(t["prompts"]) == 4 and t["expected"]["drop_folder"] == "inbox/voiceover"
    vis = _task(p, "visuals")
    assert vis["expected"]["min_count"] == 4 and all(x["prompt"] for x in vis["prompts"])
    # "check" never marks a stage done without its file
    p = client.post(f"/api/workspaces/{b}/production-tasks/{t['id']}/check").json()
    assert _st(p, "voiceover")["status"] == "waiting_for_manual_action"
    # required stages cannot be skipped; music can
    assert client.post(f"/api/workspaces/{b}/production-tasks/{vis['id']}/skip").status_code == 409
    # upload a voice-over
    wav = _wav(tmp_path / "my voice.wav")
    with wav.open("rb") as f:
        r = client.post(_url(b, p["id"], "/assets"), data={"slot": "voiceover", "license": "own recording"},
                        files={"file": ("my voice.wav", f, "audio/wav")})
    assert r.status_code == 200, r.text
    a, p = r.json()["asset"], r.json()["project"]
    assert a["kind"] == "voiceover" and a["origin"] == "imported_manual" and len(a["sha256"]) == 64
    assert a["provenance"]["original_filename"] == "my voice.wav" and 2.5 < a["duration_seconds"] < 3.5
    assert _st(p, "voiceover")["status"] == "done" and _st(p, "voiceover")["detail"]["timing"] == "estimated"
    assert _st(p, "captions")["status"] == "done"
    # wrong type for slot is rejected
    png = _png(tmp_path / "x.png")
    with png.open("rb") as f:
        r = client.post(_url(b, p["id"], "/assets"), data={"slot": "voiceover"}, files={"file": ("x.png", f, "image/png")})
    assert r.status_code == 422


def test_inbox_drop_folder_import_with_section_mapping_and_dedupe(client, two_workspaces, tmp_path):
    _, b = two_workspaces
    p = _produce(client, b)
    client.post(_url(b, p["id"], "/sources"), json={"url": "https://esa.int/x"})
    p = _ready_script(client, b, client.get(_url(b, p["id"])).json())
    inbox = Path(p["inbox_path"])
    assert inbox.is_relative_to(get_settings().media_root)
    for i, c in enumerate(["red", "blue", "green", "orange"], 1):
        _png(inbox / "visuals" / f"s{i}_shot.png", c)
    shutil.copy(inbox / "visuals" / "s1_shot.png", inbox / "visuals" / "z_copy.png")   # duplicate content
    (inbox / "visuals" / "notes.txt").write_text("not media")
    r = client.post(_url(b, p["id"], "/inbox/scan")).json()
    assert len(r["imported"]) == 4 and len(r["skipped"]) == 2
    p = r["project"]
    imgs = [a for a in p["assets"] if a["kind"] == "image"]
    assert [a["provenance"]["section_key"] for a in sorted(imgs, key=lambda a: a["position"])] == ["hook", "setup", "reveal", "loop"]
    assert _st(p, "visuals")["status"] == "done"
    assert not list((inbox / "visuals").glob("*.png"))                   # moved to _imported, never re-imported
    assert client.post(_url(b, p["id"], "/inbox/scan")).json()["imported"] == []


@pytest.mark.skipif(not HAS_ESPEAK, reason="espeak-ng required")
def test_full_pipeline_to_approval_queue(client, two_workspaces):
    _, b = two_workspaces
    p = _produce(client, b)
    pid = p["id"]
    client.post(_url(b, pid, "/sources"), json={"url": "https://science.nasa.gov/universe/black-holes/", "title": "NASA"})
    client.post(_url(b, pid, "/sources"), json={"url": "https://esa.int/black-holes", "title": "ESA"})
    p = _ready_script(client, b, client.get(_url(b, pid)).json())
    v = _st(p, "voiceover")
    assert v["status"] == "done" and v["provider"] == "espeak" and v["detail"]["timing"] == "exact"
    voice = next(a for a in p["assets"] if a["kind"] == "voiceover")
    assert voice["ai_generated"] and voice["origin"] == "local_tts" and len(voice["provenance"]["section_times"]) == 4
    assert _st(p, "visuals")["status"] == "waiting_for_manual_action"
    p = client.post(_url(b, pid, "/visuals/local-cards")).json()
    cards = [a for a in p["assets"] if a["kind"] == "image"]
    assert len(cards) == 4 and all(a["provenance"]["placeholder"] for a in cards)
    assert _st(p, "music")["status"] == "waiting_for_manual_action"
    p = client.post(f"/api/workspaces/{b}/production-tasks/{_task(p, 'music')['id']}/skip", json={"note": "no music"}).json()
    for k in ("music",):
        assert _st(p, k)["status"] == "skipped"
    for k in ("captions", "assembly", "thumbnail", "seo", "qa_technical"):
        assert _st(p, k)["status"] == "done", (k, _st(p, k))
    render = next(a for a in p["assets"] if a["kind"] == "render" and a["active"])
    assert (render["width"], render["height"]) == (1080, 1920) and render["duration_seconds"] > 3
    assert render["provenance"]["burned_captions"] is True                 # Shorts burn captions by default
    pr_ = media.probe(get_settings().media_root / render["rel_path"])
    assert pr_.has_audio and pr_.video_codec == "h264"
    thumb = next(a for a in p["assets"] if a["kind"] == "thumbnail" and a["active"])
    assert (thumb["width"], thumb["height"]) == (1280, 720)
    tech = {c["key"]: c["status"] for c in p["qa"]["qa_technical"]["checks"]}
    assert tech["integrity"] == tech["decode"] == tech["resolution"] == tech["audio_stream"] == "pass"
    assert tech["loudness"] == "pass", p["qa"]["qa_technical"]["checks"]
    seo = p["seo"]["effective"]
    assert seo["title"] and len(seo["title"]) <= 100 and "Sources:" in seo["description"] and seo["category_id"] == "27"
    # editorial + rights wait for a human confirmation
    assert _st(p, "qa_editorial")["status"] == "waiting_for_manual_action"
    assert p["status"] == "waiting_manual"
    sysc = client.post(_url(b, pid, "/confirm"), json={"key": "fact_check"}, headers={"X-Actor": "system"})
    assert sysc.status_code == 403
    p = client.post(_url(b, pid, "/confirm"), json={"key": "fact_check"}).json()
    assert _st(p, "qa_editorial")["status"] == "done"
    assert _st(p, "qa_rights")["status"] == "waiting_for_manual_action"
    rights = {c["key"]: c for c in p["qa"]["qa_rights"]["checks"]}
    assert "AI" in rights["synthetic_disclosure"]["detail"]
    p = client.post(_url(b, pid, "/confirm"), json={"key": "rights"}).json()
    assert _st(p, "package")["status"] == "done", _st(p, "package")
    assert p["status"] == "submitted" and p["package"]["state"] == "awaiting_approval"
    pkg = client.get(f"/api/workspaces/{b}/packages/{p['package']['id']}").json()
    ver = pkg["current_version"]
    assert ver["video_asset_ref"] == render["rel_path"] and ver["video_asset_sha256"] == render["sha256"]
    assert ver["thumbnail_asset_sha256"] == thumb["sha256"] and ver["synthetic_media_disclosure"] is True
    assert "https://esa.int/black-holes" in ver["evidence_links"]
    # an edit after submission creates a new version and needs fresh confirmations — the old approval cannot apply
    texts = {**SCRIPT, "loop": "So ask how close, never how big."}
    p = _ready_script(client, b, p, texts)
    assert p["script"]["revision"] == 3 and _st(p, "package")["status"] == "pending"
    assert _st(p, "qa_editorial")["status"] == "waiting_for_manual_action"
    p = client.post(_url(b, pid, "/confirm"), json={"key": "fact_check"}).json()
    p = client.post(_url(b, pid, "/confirm"), json={"key": "rights"}).json()
    assert p["package"]["version_number"] == 2 and p["package"]["state"] == "awaiting_approval"
    renders = [a for a in p["assets"] if a["kind"] == "render"]
    assert len(renders) == 2 and sum(a["active"] for a in renders) == 1
    # file endpoint serves the render
    f = client.get(f"/api/workspaces/{b}/production-assets/{render['id']}/file")
    assert f.status_code == 200 and len(f.content) == render["size_bytes"]


@pytest.mark.skipif(not HAS_ESPEAK, reason="espeak-ng required")
def test_tampered_render_fails_technical_qa(client, two_workspaces, session):
    from app.models_production import ProductionProject
    from app.services import production as pr
    _, b = two_workspaces
    p = _produce(client, b)
    client.post(_url(b, p["id"], "/sources"), json={"url": "https://esa.int/x"})
    p = _ready_script(client, b, client.get(_url(b, p["id"])).json())
    p = client.post(_url(b, p["id"], "/visuals/local-cards")).json()
    p = client.post(f"/api/workspaces/{b}/production-tasks/{_task(p, 'music')['id']}/skip").json()
    render = next(a for a in p["assets"] if a["kind"] == "render" and a["active"])
    with (get_settings().media_root / render["rel_path"]).open("ab") as fh:
        fh.write(b"tampered")
    proj = session.get(ProductionProject, p["id"])
    checks = {c["key"]: c["status"] for c in pr.qa_technical(session, proj)}
    assert checks["integrity"] == "fail"


def test_long_form_seo_chapters_and_no_caption_burn(client, two_workspaces, session, tmp_path):
    from app.models_production import ProductionProject
    from app.services import production as pr
    _, b = two_workspaces
    p = _produce(client, b, fmt="long_form_candidate", title="How black holes form", dur=120)
    assert len(p["outline"]) == 8 and p["options"]["burn_captions"] is False
    proj = session.get(ProductionProject, p["id"])
    long_text = {k: " ".join(["word"] * 40) + "." for k in ("hook", "promise", "context", "point1", "point2", "point3", "payoff", "cta")}
    proj.script = {**proj.script, "sections": [{**s, "text": long_text[s["key"]]} for s in proj.script["sections"]]}
    proj.sources = [{"url": "https://nasa.gov/a", "title": "NASA"}]
    session.commit()
    seo = pr.build_seo(session, proj)
    assert seo["chapters"] and seo["chapters"][0]["t"] == 0.0 and len(seo["chapters"]) >= 3
    assert all(b_["t"] - a_["t"] >= 10 for a_, b_ in zip(seo["chapters"], seo["chapters"][1:]))
    assert "0:00 " in seo["description"] and seo["chapter_timing"] == "estimated"


def test_planner_schedules_selected_ideas_by_cadence(client, two_workspaces):
    _, b = two_workspaces
    ids = []
    for i in range(3):
        ids.append(_idea(client, b, title=f"Short idea {i}")["id"])
    ids.append(_idea(client, b, fmt="long_form_candidate", title="Long idea", dur=600)["id"])
    for i in ids:
        client.patch(f"/api/workspaces/{b}/content-ideas/{i}", json={"status": "selected"})
    r = client.post(f"/api/workspaces/{b}/planner/schedule", json={"start": "2027-01-04"}).json()
    assert r["assigned"] == 4 and r["unscheduled"] == 0
    shorts = sorted(x["planned_for"] for x in r["items"] if x["format"] == "short_candidate")
    longs = [x["planned_for"] for x in r["items"] if x["format"] == "long_form_candidate"]
    assert shorts[0] == "2027-01-04" and len(set(shorts)) == 3 and longs == ["2027-01-04"]
    # manual reschedule and clearing
    client.patch(f"/api/workspaces/{b}/content-ideas/{ids[3]}", json={"planned_for": "2027-02-01"})
    items = {x["idea_id"]: x for x in client.get(f"/api/workspaces/{b}/planner").json()["items"]}
    assert items[ids[3]]["planned_for"] == "2027-02-01"
    # scheduling again does not move existing slots
    assert client.post(f"/api/workspaces/{b}/planner/schedule").json()["assigned"] == 0
    # a produced idea shows its pipeline progress in the planner
    client.post(f"/api/workspaces/{b}/content-ideas/{ids[0]}/produce")
    items = {x["idea_id"]: x for x in client.get(f"/api/workspaces/{b}/planner").json()["items"]}
    assert items[ids[0]]["project_status"] == "waiting_manual" and items[ids[0]]["progress"]["total"] == 16


def test_workspace_isolation_and_token(client, two_workspaces, tmp_path):
    a, b = two_workspaces
    p = _produce(client, b)
    assert client.get(_url(a, p["id"])).status_code == 404
    assert client.post(_url(a, p["id"], "/advance")).status_code == 404
    t = p["tasks"][0]
    assert client.post(f"/api/workspaces/{a}/production-tasks/{t['id']}/check").status_code == 404
    assert client.post(f"/api/workspaces/{a}/content-ideas/{p['idea_id']}/produce").status_code == 404
    r = client.post(_url(b, p["id"], "/advance"), headers={"X-Local-Token": "wrong"})
    assert r.status_code in (401, 403)
    assert client.get(f"/api/workspaces/{a}/production").json() == []
    # cancelled projects cannot advance; the idea can be produced again
    client.post(_url(b, p["id"], "/cancel"))
    assert client.post(_url(b, p["id"], "/advance")).status_code == 409
    p2 = client.post(f"/api/workspaces/{b}/content-ideas/{p['idea_id']}/produce").json()
    assert p2["id"] != p["id"]


def test_media_helpers(tmp_path):
    srt = media.build_srt([("Hello there. This is a test.", 0.0, 2.0), ("Second part.", 2.0, 3.0)])
    assert srt.startswith("1\n00:00:00,000 --> ") and srt.count(" --> ") >= 2
    assert media.srt_time(3661.5) == "01:01:01,500"
    card = media.text_card(tmp_path / "c.png", "A fairly long sentence that must wrap onto several lines", (1080, 1920))
    pr_ = media.probe(card)
    assert (pr_.width, pr_.height) == (1080, 1920) and pr_.duration is None
    th = media.thumbnail(tmp_path / "t.jpg", card, "Why black holes do not eat everything")
    assert (media.probe(th).width, media.probe(th).height) == (1280, 720)
