"""Shared credentials, ElevenLabs voice per channel, real photos from NASA / Pexels (fakes only — no network)."""
import shutil
import subprocess
from pathlib import Path

import pytest

from app.integrations import elevenlabs, stock_media
from tests.test_production import SCRIPT, _png, _produce, _ready_script, _st, _task, _url

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")


class FakeEleven:
    is_mock = True

    def __init__(self):
        self.calls = []
        self.models_used = []

    def voices(self):
        return [{"voice_id": "voiceA", "name": "Linh", "category": "premade", "labels": {}, "preview_url": None},
                {"voice_id": "voiceB", "name": "Minh", "category": "premade", "labels": {}, "preview_url": None}]

    def subscription(self):
        return {"tier": "creator", "character_count": 10, "character_limit": 100000}

    def models(self):
        return [{"id": "eleven_v4", "label": "v4", "languages": ["en", "vi"], "max_characters": 100000},
                {"id": "eleven_multilingual_v2", "label": "v2", "languages": ["en"], "max_characters": 10000}]

    def tts_timed(self, voice_id, text, out, model_id=None, language_code=None):
        self.calls.append((voice_id, text))
        self.models_used.append((model_id, language_code))
        secs = max(1.0, len(text.split()) / 3)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=300:duration={secs}",
                        "-f", "mp3", str(out)], check=True)
        n = len(text)
        return {"request_id": f"req{len(self.calls)}", "characters": n, "character_cost": str(n),
                "starts": [secs * i / n for i in range(n)], "ends": [secs * (i + 1) / n for i in range(n)]}

    def tts(self, voice_id, text, out, model_id=elevenlabs.DEFAULT_MODEL, language_code=None):
        self.calls.append((voice_id, text))
        secs = max(1.0, len(text.split()) / 3)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=300:duration={secs}",
                        "-f", "mp3", str(out)], check=True)
        return {"request_id": f"req{len(self.calls)}", "characters": len(text)}


@pytest.fixture()
def eleven():
    f = FakeEleven()
    elevenlabs.set_client(f)
    yield f
    elevenlabs.set_client(None)


class FakeStock:
    def __init__(self, provider, tmp: Path):
        self.provider, self.tmp = provider, tmp

    def _item(self, i):
        return stock_media.StockItem(self.provider, str(i), "image", f"Photo {i}", None, f"https://example.org/{i}",
                                     "Jane Doe", stock_media.PEXELS_LICENSE if self.provider == "pexels" else stock_media.NASA_LICENSE,
                                     1920, 1080, download_url=f"https://images-assets.nasa.gov/{i}.png")

    def search(self, q, kind="image", page=1, orientation=None):
        return [self._item(i) for i in range(1, 6)]

    def resolve(self, item_id, kind="image"):
        return self._item(item_id)


@pytest.fixture()
def stock(monkeypatch, tmp_path):
    colors = ["red", "blue", "green", "orange", "purple"]

    def fake_download(url, out, max_bytes=0):
        assert stock_media.ALLOWED_DOWNLOAD_HOSTS.match(url)
        i = int(url.rsplit("/", 1)[1].split(".")[0])
        _png(Path(str(out)).with_suffix(".png"), colors[i % 5], "1280x720")
        Path(str(out)).with_suffix(".png").rename(out)
        return out
    monkeypatch.setattr(stock_media, "download", fake_download)
    for name in ("nasa", "pexels"):
        stock_media.set_provider(name, FakeStock(name, tmp_path))
    yield
    for name in ("nasa", "pexels"):
        stock_media.set_provider(name, None)


# ------------------------------------------------------------------ secrets
def test_secrets_are_stored_but_never_returned(client):
    r = client.get("/api/settings/integrations").json()
    names = {i["name"]: i for i in r["items"]}
    assert {"youtube_api_key", "elevenlabs_api_key", "pexels_api_key", "gemini_api_key"} <= set(names)
    assert names["elevenlabs_api_key"]["configured"] is False
    r = client.put("/api/settings/integrations/elevenlabs_api_key", json={"value": "sk_test_1234567890abcd"})
    assert r.status_code == 200
    body = r.text
    assert "sk_test_1234567890abcd" not in body
    el = next(i for i in r.json()["items"] if i["name"] == "elevenlabs_api_key")
    assert el["configured"] and el["hint"] == "••••abcd" and el["source"] == "app_settings"
    assert elevenlabs.configured()
    assert client.put("/api/settings/integrations/elevenlabs_api_key", json={"value": "has space inside"}).status_code == 422
    assert client.put("/api/settings/integrations/nope", json={"value": "x" * 20}).status_code == 422
    assert client.put("/api/settings/integrations/pexels_api_key", json={"value": "abcdefghijk"},
                      headers={"X-Local-Token": "wrong"}).status_code in (401, 403)
    r = client.delete("/api/settings/integrations/elevenlabs_api_key").json()
    assert not next(i for i in r["items"] if i["name"] == "elevenlabs_api_key")["configured"]


def test_environment_variable_wins(client, monkeypatch):
    monkeypatch.setenv("PEXELS_API_KEY", "envkey123456")
    p = next(i for i in client.get("/api/settings/integrations").json()["items"] if i["name"] == "pexels_api_key")
    assert p["source"] == "environment" and p["hint"] == "••••3456"


def test_workspace_settings_reject_secrets(client, two_workspaces):
    a, _ = two_workspaces
    assert client.put(f"/api/workspaces/{a}/settings", json={"elevenlabs_api_key": "x"}).status_code == 409


# ------------------------------------------------------------------ ElevenLabs
def test_elevenlabs_voice_per_channel_with_cache(client, two_workspaces, eleven):
    a, b = two_workspaces
    vs = client.get("/api/settings/elevenlabs/voices").json()
    assert [v["voice_id"] for v in vs["voices"]] == ["voiceA", "voiceB"] and vs["models"]
    assert client.put(f"/api/workspaces/{b}/voice", json={"voice_id": "voiceA", "voice_name": "Linh"}).status_code == 200
    assert client.get(f"/api/workspaces/{a}/voice").json()["voice"] == {}            # per channel
    p = _produce(client, b)
    client.post(_url(b, p["id"], "/sources"), json={"url": "https://esa.int/x"})
    p = _ready_script(client, b, client.get(_url(b, p["id"])).json())
    v = _st(p, "voiceover")
    assert v["status"] == "done" and v["provider"] == "elevenlabs" and v["detail"]["timing"] == "exact"
    voice = next(x for x in p["assets"] if x["kind"] == "voiceover" and x["active"])
    assert voice["origin"] == "ai_tts" and voice["ai_generated"] and "ElevenLabs" in voice["license"]
    pv = voice["provenance"]
    assert pv["voice_id"] == "voiceA" and pv["characters_billed"] == len("\n\n".join(SCRIPT.values()))
    # whole script read in one request (natural flow); language-capable model chosen automatically
    assert len(eleven.calls) == 1 and pv["requests"] == 1 and eleven.models_used[0] == ("eleven_v4", "en")
    st = pv["section_times"]
    assert [x["key"] for x in st] == list(SCRIPT) and all(a["end"] <= b2["start"] for a, b2 in zip(st, st[1:]))
    # same script again: served from cache, no new charge
    client.patch(_url(b, p["id"], "/options"), json={"voice_provider": "elevenlabs"})
    assert len(eleven.calls) == 1
    p = _ready_script(client, b, p, {**SCRIPT, "loop": "Ask how close, never how big."})
    assert len(eleven.calls) == 2
    # changing the channel voice regenerates projects still in production
    r = client.put(f"/api/workspaces/{b}/voice", json={"voice_id": "voiceB", "voice_name": "Minh"}).json()
    assert r["projects_updated"] == 1
    p = client.get(_url(b, p["id"])).json()
    voice = next(x for x in p["assets"] if x["kind"] == "voiceover" and x["active"])
    assert voice["provenance"]["voice_id"] == "voiceB" and len(eleven.calls) == 3
    # an imported human recording still wins over generated voices
    assert sum(1 for x in p["assets"] if x["kind"] == "voiceover" and x["active"]) == 1


def test_elevenlabs_requested_without_key_becomes_a_task(client, two_workspaces):
    _, b = two_workspaces
    p = _produce(client, b)
    client.post(_url(b, p["id"], "/sources"), json={"url": "https://esa.int/x"})
    client.patch(_url(b, p["id"], "/options"), json={"voice_provider": "elevenlabs"})
    p = _ready_script(client, b, client.get(_url(b, p["id"])).json())
    assert _st(p, "voiceover")["status"] == "waiting_for_manual_action"
    assert "ElevenLabs API key" in _task(p, "voiceover")["expected"]["reason"]
    assert client.get("/api/settings/elevenlabs/voices").status_code == 503


def test_elevenlabs_error_fails_stage_without_fake_success(client, two_workspaces, eleven):
    _, b = two_workspaces

    def boom(*a, **k):
        raise elevenlabs.ElevenLabsError("ElevenLabs lỗi 401: invalid key", code="elevenlabs_unauthorized")
    eleven.tts = eleven.tts_timed = boom
    client.put(f"/api/workspaces/{b}/voice", json={"voice_id": "voiceA"})
    p = _produce(client, b)
    client.post(_url(b, p["id"], "/sources"), json={"url": "https://esa.int/x"})
    p = _ready_script(client, b, client.get(_url(b, p["id"])).json())
    v = _st(p, "voiceover")
    assert v["status"] == "failed" and "401" in v["error"]
    assert not [x for x in p["assets"] if x["kind"] == "voiceover"]


# ------------------------------------------------------------------ stock photos
def test_stock_search_and_import_with_licence_and_credits(client, two_workspaces, stock):
    _, b = two_workspaces
    p = _produce(client, b)
    client.post(_url(b, p["id"], "/sources"), json={"url": "https://esa.int/x"})
    p = _ready_script(client, b, client.get(_url(b, p["id"])).json())
    r = client.get(_url(b, p["id"], "/stock/search"), params={"provider": "nasa", "q": "black hole"}).json()
    assert len(r["items"]) == 5 and "download_url" not in r["items"][0] and r["note"]
    assert client.get(_url(b, p["id"], "/stock/search"), params={"provider": "nasa", "q": " "}).status_code == 422
    assert client.get(_url(b, p["id"], "/stock/search"), params={"provider": "evil", "q": "x"}).status_code == 422
    for i, sec in enumerate(["hook", "setup", "reveal"], 1):
        r = client.post(_url(b, p["id"], "/stock/import"), json={"provider": "nasa", "id": str(i), "section_key": sec})
        assert r.status_code == 200, r.text
    r = client.post(_url(b, p["id"], "/stock/import"), json={"provider": "pexels", "id": "4", "section_key": "loop"})
    a, p = r.json()["asset"], r.json()["project"]
    assert a["origin"] == "stock_library" and a["license"].startswith("Pexels License")
    assert a["provenance"]["stock"]["author"] == "Jane Doe" and a["provenance"]["section_key"] == "loop"
    assert _st(p, "visuals")["status"] == "done"
    assert client.post(_url(b, p["id"], "/stock/import"), json={"provider": "nasa", "id": "1"}).status_code == 409
    r = client.get(_url(b, p["id"], "/stock/search"), params={"provider": "nasa", "q": "x"}).json()
    assert r["items"][0]["already_used"] is True
    # thumbnail uses the first real photo; description credits the libraries
    th = next(x for x in p["assets"] if x["kind"] == "thumbnail" and x["active"])
    assert th["provenance"]["base_asset_id"] is not None
    if shutil.which("espeak-ng"):   # without a local voice the pipeline stops at the voiceover task, before SEO
        desc = p["seo"]["effective"]["description"]
        assert "NASA" in desc and "Jane Doe / Pexels" in desc
    assert client.post(_url(b, p["id"], "/stock/import"), json={"provider": "nasa", "id": "x", "kind": "gif"}).status_code == 422


def test_stock_download_host_allowlist(tmp_path):
    with pytest.raises(stock_media.StockError):
        stock_media.download("https://evil.example.com/a.jpg", tmp_path / "a.jpg")
    assert stock_media.ALLOWED_DOWNLOAD_HOSTS.match("https://images-assets.nasa.gov/image/x~large.jpg")
    assert stock_media.ALLOWED_DOWNLOAD_HOSTS.match("https://images.pexels.com/photos/1/x.jpeg")
    assert not stock_media.ALLOWED_DOWNLOAD_HOSTS.match("https://nasa.gov.evil.com/x.jpg")


def test_pexels_without_key_is_not_configured(client, two_workspaces):
    _, b = two_workspaces
    p = _produce(client, b)
    r = client.get(_url(b, p["id"], "/stock/search"), params={"provider": "pexels", "q": "earth"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "pexels_not_configured"
