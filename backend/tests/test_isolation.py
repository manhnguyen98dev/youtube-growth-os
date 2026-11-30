"""Acceptance §32.1 and §32.15 — workspace isolation and channel mapping."""
from tests.conftest import A_CH, B_CH, approve_body, make_package


def test_two_workspaces_map_to_distinct_channels(client, two_workspaces):
    a, b = two_workspaces
    wa = client.get(f"/api/workspaces/{a}").json()
    wb = client.get(f"/api/workspaces/{b}").json()
    assert wa["authorization"]["youtube_channel_id"] == A_CH
    assert wb["authorization"]["youtube_channel_id"] == B_CH
    assert wa["authorization"]["is_mock"] and wb["authorization"]["is_mock"]


def test_channel_cannot_be_mapped_to_two_workspaces(client, two_workspaces):
    c = client.post("/api/workspaces", json={"slug": "ws-c", "name": "C"}).json()
    r = client.post(f"/api/workspaces/{c['id']}/connect-youtube",
                    json={"account_subject": "mock-google-sub-001", "channel_id": A_CH})
    assert r.status_code == 409 and r.json()["error"]["code"] == "channel_already_mapped"


def test_channel_must_belong_to_the_authorized_account(client, two_workspaces):
    c = client.post("/api/workspaces", json={"slug": "ws-c", "name": "C"}).json()
    r = client.post(f"/api/workspaces/{c['id']}/connect-youtube",
                    json={"account_subject": "mock-google-sub-002", "channel_id": "UCmockBRANDACCOUNTAAAAAA"})
    assert r.status_code == 404


def test_explicit_channel_choice_for_multi_channel_account(client, two_workspaces):
    # Account A owns two channels; the second (non-primary) one can be chosen explicitly.
    c = client.post("/api/workspaces", json={"slug": "ws-c", "name": "C"}).json()
    r = client.post(f"/api/workspaces/{c['id']}/connect-youtube",
                    json={"account_subject": "mock-google-sub-001", "channel_id": "UCmockBRANDACCOUNTAAAAAA"})
    assert r.status_code == 200 and r.json()["youtube_channel_id"] == "UCmockBRANDACCOUNTAAAAAA"


def test_workspace_a_cannot_read_alter_approve_or_publish_b(client, two_workspaces, gw):
    a, b = two_workspaces
    pb, vb, apb = make_package(client, b)
    # read
    assert client.get(f"/api/workspaces/{a}/packages/{pb}").status_code == 404
    assert client.get(f"/api/approvals/{apb['id']}", params={"workspace_id": a}).status_code == 404
    assert all(p["id"] != pb for p in client.get(f"/api/workspaces/{a}/packages").json())
    assert client.get(f"/api/workspaces/{a}/events", params={"package_id": pb}).json() == []
    # alter
    assert client.post(f"/api/workspaces/{a}/packages/{pb}/versions", json={"title": "hijack"}).status_code == 404
    assert client.post(f"/api/workspaces/{a}/packages/{pb}/transition", json={"to_state": "cancelled"}).status_code == 404
    # approve / reject with A's scope
    assert client.post(f"/api/approvals/{apb['id']}/approve", json=approve_body(a, vb, B_CH)).status_code == 404
    assert client.post(f"/api/approvals/{apb['id']}/reject", json={"workspace_id": a}).status_code == 404
    # B approves its own; then A tries to upload/publish it
    assert client.post(f"/api/approvals/{apb['id']}/approve", json=approve_body(b, vb, B_CH)).status_code == 200
    assert client.post(f"/api/approvals/{apb['id']}/upload-private", json={"workspace_id": a}).status_code == 404
    assert client.post(f"/api/publishing/{pb}/schedule", json={"workspace_id": a}).status_code == 404
    assert gw.calls == [c for c in gw.calls if c[0] == "get_account"]  # nothing uploaded
    assert client.get(f"/api/workspaces/{b}/packages/{pb}").json()["state"] == "approved"


def test_version_target_is_workspace_channel(client, two_workspaces):
    a, b = two_workspaces
    _, va, _ = make_package(client, a, submit=False)
    _, vb, _ = make_package(client, b, submit=False)
    assert va["target_channel_id"] == A_CH and vb["target_channel_id"] == B_CH


def test_secrets_rejected_in_workspace_settings(client, two_workspaces):
    a, _ = two_workspaces
    assert client.put(f"/api/workspaces/{a}/settings", json={"vidiq_api_key": "x"}).status_code == 409
    assert client.put(f"/api/workspaces/{a}/settings", json={"upload_days": ["mon"]}).json() == {"upload_days": ["mon"]}
