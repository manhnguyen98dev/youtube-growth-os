"""Acceptance §32.8–12, §32.17 — mandatory, version-specific approval gate."""
from datetime import UTC, datetime, timedelta

import pytest

from app.models import ApprovalEvent, Job, JobStatus, PackageState
from app.services import packages as pk
from app.services.system import recover_after_restart
from tests.conftest import A_CH, B_CH, approve_body, make_package


def _state(client, ws, pid):
    return client.get(f"/api/workspaces/{ws}/packages/{pid}").json()["state"]


def test_writes_require_local_token(client, two_workspaces):
    a, _ = two_workspaces
    r = client.post(f"/api/workspaces/{a}/packages", json={"working_title": "x"}, headers={"X-Local-Token": "nope"})
    assert r.status_code == 401


def test_no_upload_or_publish_before_approval(client, two_workspaces, gw):
    a, _ = two_workspaces
    pid, v, appr = make_package(client, a)
    assert _state(client, a, pid) == "awaiting_approval"
    assert client.post(f"/api/approvals/{appr['id']}/upload-private", json={"workspace_id": a}).status_code == 403
    assert client.post(f"/api/publishing/{pid}/schedule", json={"workspace_id": a}).status_code == 403
    for target in ("approved", "uploading_private", "uploaded_private", "scheduled", "published", "verified"):
        r = client.post(f"/api/workspaces/{a}/packages/{pid}/transition", json={"to_state": target})
        assert r.status_code == 409, target
    assert gw.visibility_changes() == []
    assert not any(c[0] == "upload_private" for c in gw.calls)


@pytest.mark.parametrize("stage", ["draft", "production_in_progress", "qa_passed"])
def test_publish_blocked_in_every_pre_approval_stage(client, two_workspaces, gw, stage):
    a, _ = two_workspaces
    pid = client.post(f"/api/workspaces/{a}/packages", json={"working_title": "t"}).json()["id"]
    if stage != "draft":
        client.post(f"/api/workspaces/{a}/packages/{pid}/versions", json={"title": "t", "visibility": "public"})
    if stage == "qa_passed":
        client.post(f"/api/workspaces/{a}/packages/{pid}/qa", json={"passed": True})
    assert _state(client, a, pid) == stage
    assert client.post(f"/api/publishing/{pid}/schedule", json={"workspace_id": a}).status_code == 403
    assert gw.visibility_changes() == []


def test_approve_requires_exact_hash_version_and_channel(client, two_workspaces):
    a, _ = two_workspaces
    pid, v, appr = make_package(client, a)
    url = f"/api/approvals/{appr['id']}/approve"
    assert client.post(url, json={**approve_body(a, v, A_CH), "content_hash": "0" * 64}).json()["error"]["code"] == "hash_mismatch"
    assert client.post(url, json={**approve_body(a, v, A_CH), "version_id": v["id"] + 999}).json()["error"]["code"] == "stale_version"
    assert client.post(url, json=approve_body(a, v, B_CH)).json()["error"]["code"] == "destination_channel_mismatch"
    assert _state(client, a, pid) == "awaiting_approval"
    assert client.post(url, json=approve_body(a, v, A_CH)).status_code == 200
    assert _state(client, a, pid) == "approved"
    # cannot approve twice
    assert client.post(url, json=approve_body(a, v, A_CH)).status_code == 403


@pytest.mark.parametrize("actor", ["system", "scheduler", "telegram", "ai"])
def test_system_actors_cannot_approve(client, two_workspaces, actor):
    a, _ = two_workspaces
    _, v, appr = make_package(client, a)
    r = client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(a, v, A_CH), headers={"X-Actor": actor})
    assert r.status_code == 403


def test_change_after_approval_expires_it(client, two_workspaces, gw):
    a, _ = two_workspaces
    pid, v, appr = make_package(client, a)
    client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(a, v, A_CH))
    r = client.post(f"/api/workspaces/{a}/packages/{pid}/versions",
                    json={"title": "Changed title", "description": "desc", "tags": ["x"], "visibility": "public",
                          "video_asset_ref": "demo://v.mp4", "thumbnail_asset_ref": "demo://t.png"})
    assert r.status_code == 201
    assert _state(client, a, pid) == "approval_expired"
    old = client.get(f"/api/approvals/{appr['id']}", params={"workspace_id": a}).json()
    assert old["status"] == "expired" and old["is_current_version"] is False
    assert client.post(f"/api/approvals/{appr['id']}/upload-private", json={"workspace_id": a}).status_code == 403
    assert not any(c[0] == "upload_private" for c in gw.calls)


@pytest.mark.parametrize("field,value", [("title", "New"), ("description", "new"), ("thumbnail_asset_ref", "demo://t2.png"),
                                         ("visibility", "unlisted"), ("video_asset_ref", "demo://v2.mp4")])
def test_any_material_change_while_awaiting_expires(client, two_workspaces, field, value):
    a, _ = two_workspaces
    pid, v, appr = make_package(client, a)
    body = {"title": v["title"], "description": v["description"], "tags": v["tags"], "visibility": v["visibility"],
            "video_asset_ref": v["video_asset_ref"], "thumbnail_asset_ref": v["thumbnail_asset_ref"], field: value}
    assert client.post(f"/api/workspaces/{a}/packages/{pid}/versions", json=body).status_code == 201
    assert _state(client, a, pid) == "approval_expired"
    assert client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(a, v, A_CH)).status_code == 403


def test_happy_path_private_upload_schedule_verify(client, two_workspaces, gw):
    a, _ = two_workspaces
    when = (datetime.now(UTC) + timedelta(days=2)).replace(microsecond=0).isoformat()
    pid, v, appr = make_package(client, a, scheduled=when)
    assert client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(a, v, A_CH)).status_code == 200
    up = client.post(f"/api/approvals/{appr['id']}/upload-private", json={"workspace_id": a})
    assert up.status_code == 200, up.text
    up = up.json()
    assert up["is_mock"] and up["readback_channel_id"] == A_CH and up["readback_privacy_status"] == "private"
    # idempotent retry does not upload twice
    assert client.post(f"/api/approvals/{appr['id']}/upload-private", json={"workspace_id": a}).json()["id"] == up["id"]
    assert sum(1 for c in gw.calls if c[0] == "upload_private") == 1
    pub = client.post(f"/api/publishing/{pid}/schedule", json={"workspace_id": a}).json()
    assert pub["action"] == "schedule" and pub["status"] == "succeeded"
    assert gw.visibility_changes()[0]["privacy_status"] == "private"  # scheduled release stays private until publishAt
    assert _state(client, a, pid) == "verified"
    types = [e["event_type"] for e in client.get(f"/api/workspaces/{a}/events", params={"package_id": pid}).json()]
    for t in ("package_created", "version_created", "qa_recorded", "submitted_for_approval", "approved",
              "upload_started", "uploaded_private", "scheduled", "verified"):
        assert t in types


def test_readback_on_wrong_channel_fails_upload(client, two_workspaces, gw):
    a, _ = two_workspaces
    pid, v, appr = make_package(client, a)
    client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(a, v, A_CH))
    gw.force_readback_channel = B_CH
    r = client.post(f"/api/approvals/{appr['id']}/upload-private", json={"workspace_id": a})
    assert r.status_code == 409 and r.json()["error"]["code"] == "destination_channel_mismatch"
    assert _state(client, a, pid) == "upload_failed"
    assert client.post(f"/api/publishing/{pid}/schedule", json={"workspace_id": a}).status_code == 403


def test_rebinding_workspace_channel_after_approval_blocks_upload(client, two_workspaces, gw):
    a, _ = two_workspaces
    pid, v, appr = make_package(client, a)
    client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(a, v, A_CH))
    assert client.delete(f"/api/workspaces/{a}/connect-youtube").status_code == 204
    client.post(f"/api/workspaces/{a}/connect-youtube",
                json={"account_subject": "mock-google-sub-001", "channel_id": "UCmockBRANDACCOUNTAAAAAA"})
    r = client.post(f"/api/approvals/{appr['id']}/upload-private", json={"workspace_id": a})
    assert r.status_code == 409 and r.json()["error"]["code"] == "destination_channel_mismatch"
    assert not any(c[0] == "upload_private" for c in gw.calls)


def test_reject_and_request_changes(client, two_workspaces):
    a, _ = two_workspaces
    p1, _, ap1 = make_package(client, a, title="one")
    p2, _, ap2 = make_package(client, a, title="two")
    assert client.post(f"/api/approvals/{ap1['id']}/reject", json={"workspace_id": a, "note": "off-topic"}).status_code == 200
    assert client.post(f"/api/approvals/{ap2['id']}/request-changes", json={"workspace_id": a, "note": "fix hook"}).status_code == 200
    assert _state(client, a, p1) == "rejected" and _state(client, a, p2) == "changes_requested"


def test_global_pause_blocks_upload(client, two_workspaces, gw):
    a, _ = two_workspaces
    pid, v, appr = make_package(client, a)
    client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(a, v, A_CH))
    client.post("/api/system/pause")
    assert client.post(f"/api/approvals/{appr['id']}/upload-private", json={"workspace_id": a}).status_code == 423
    client.post("/api/system/resume")
    assert client.post(f"/api/approvals/{appr['id']}/upload-private", json={"workspace_id": a}).status_code == 200


def test_restart_recovery_never_approves(client, two_workspaces, session):
    a, _ = two_workspaces
    pid, _, _ = make_package(client, a)
    session.add(Job(workspace_id=a, job_type="production", status=JobStatus.running))
    session.commit()
    assert recover_after_restart(session) == 1
    assert _state(client, a, pid) == "awaiting_approval"
    assert client.get("/api/jobs").json()[0]["status"] == "interrupted"


def test_audit_trail_records_actor_and_hash(client, two_workspaces, session):
    a, _ = two_workspaces
    pid, v, appr = make_package(client, a)
    client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(a, v, A_CH))
    ev = session.query(ApprovalEvent).filter_by(package_id=pid, event_type="approved").one()
    assert ev.actor == "manh" and ev.payload["content_hash"] == v["content_hash"]


def test_transition_table_never_skips_the_gate():
    S = PackageState
    for frm, targets in pk.ALLOWED_TRANSITIONS.items():
        if S.approved in targets:
            assert frm == S.awaiting_approval
        if targets & {S.uploading_private}:
            assert frm in {S.approved, S.upload_failed}
        if targets & {S.scheduled, S.published}:
            assert frm == S.uploaded_private


def test_package_scoped_upload_respects_gate_and_scope(client, two_workspaces, gw):
    a, b = two_workspaces
    pid, v, appr = make_package(client, a)
    assert client.post(f"/api/workspaces/{a}/packages/{pid}/upload-private").status_code == 403
    client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(a, v, A_CH))
    assert client.post(f"/api/workspaces/{b}/packages/{pid}/upload-private").status_code == 404
    assert client.post(f"/api/workspaces/{a}/packages/{pid}/upload-private").status_code == 200
