from datetime import UTC, datetime, timedelta, timezone

from app.logging_setup import redact
from app.services.packages import compute_content_hash

BASE = {"title": "T", "description": "D", "tags": ["a"], "category_id": "27", "playlist_id": None, "language": "vi",
        "visibility": "public", "scheduled_publish_at": datetime(2026, 12, 1, 5, tzinfo=UTC),
        "video_asset_ref": "v", "video_asset_sha256": None, "thumbnail_asset_ref": "t", "thumbnail_asset_sha256": None,
        "target_channel_id": "UC1", "synthetic_media_disclosure": False}


def test_hash_is_deterministic_and_timezone_normalised():
    other_tz = {**BASE, "scheduled_publish_at": datetime(2026, 12, 1, 12, tzinfo=timezone(timedelta(hours=7)))}
    assert compute_content_hash(BASE) == compute_content_hash(dict(BASE)) == compute_content_hash(other_tz)


def test_hash_changes_on_every_material_field():
    h = compute_content_hash(BASE)
    for k, v in [("title", "X"), ("description", "X"), ("tags", ["b"]), ("visibility", "private"),
                 ("thumbnail_asset_ref", "t2"), ("video_asset_ref", "v2"), ("target_channel_id", "UC2"),
                 ("scheduled_publish_at", None), ("synthetic_media_disclosure", True), ("category_id", "22")]:
        assert compute_content_hash({**BASE, k: v}) != h, k


def test_redaction():
    s = redact("refresh_token=abc123def access_token: ya29.AAAbbb key=AIzaSyA1234567890abcdefghijk sk-ant-xyz",
               secrets=["supersecretvalue"])
    assert "abc123def" not in s and "ya29.AAAbbb" not in s and "AIzaSy" not in s and "sk-ant-xyz" not in s
    assert "hello supersecretvalue" not in redact("hello supersecretvalue", ["supersecretvalue"])


def test_scheduled_time_with_offset_roundtrips_as_utc(client, two_workspaces):
    from tests.conftest import A_CH, approve_body
    a, _ = two_workspaces
    pid = client.post(f"/api/workspaces/{a}/packages", json={"working_title": "t"}).json()["id"]
    v = client.post(f"/api/workspaces/{a}/packages/{pid}/versions",
                    json={"title": "t", "visibility": "public", "scheduled_publish_at": "2026-12-24T19:00:00+07:00"}).json()
    assert v["scheduled_publish_at"].startswith("2026-12-24T12:00:00") and v["scheduled_publish_at"].endswith(("Z", "+00:00"))
    client.post(f"/api/workspaces/{a}/packages/{pid}/qa", json={"passed": True})
    appr = client.post(f"/api/workspaces/{a}/packages/{pid}/submit").json()
    # hash recomputed from the DB row must equal the hash shown to the reviewer
    assert client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(a, v, A_CH)).status_code == 200
