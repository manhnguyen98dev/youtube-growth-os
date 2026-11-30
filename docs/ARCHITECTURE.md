# Architecture (Milestone 1)

```mermaid
flowchart LR
  subgraph Desktop["Tauri 2 desktop (Windows)"]
    UI["Vue 3 + TS\nPortfolio · Workspace · Approval Queue · Automation"]
    Tray["System tray\nopen / quit"]
  end
  subgraph Backend["Python backend — 127.0.0.1:8765"]
    API["FastAPI routes\n(X-Local-Token on writes)"]
    Scope["Workspace scope guard\n(row-level isolation)"]
    Pkg["Package & approval service\nstate machine · immutable versions · content hash"]
    Pub["Publisher\nre-checks approval + destination"]
    Sys["System: global pause, restart recovery"]
    GW["YouTubeGateway\nMock (now) · Google OAuth (M6)"]
  end
  DB[("SQLite (dev) / PostgreSQL (prod)\nAlembic migrations")]
  YT["YouTube Data API v3\n(not connected yet)"]
  UI -->|HTTP JSON| API
  API --> Scope --> Pkg --> DB
  API --> Pub --> GW
  Pub --> Pkg
  GW -.->|Milestone 6| YT
  Sys --> DB
```

## Approval gate (the core safety property)

```
draft → research_ready → production_in_progress → qa_passed / qa_failed
qa_passed → awaiting_approval  (submit: freezes version id + content hash + destination channel)
awaiting_approval → approved    ONLY via POST /api/approvals/{id}/approve by a human actor,
                                 sending the exact version_id, content_hash and target_channel_id
approved → uploading_private → uploaded_private   (forced privacy=private, read-back verified)
uploaded_private → scheduled | published → verified   (approved visibility/publishAt only)
Any new version while awaiting/approved/uploaded → approval_expired (approval row = expired)
```

- The generic `/transition` endpoint can only reach `research_ready`, `production_in_progress`, `cancelled`.
- Actors `system`, `scheduler`, `worker`, `telegram`, `ai` can never approve.
- `upload_private` and `schedule_or_publish` both call `valid_approval_for_current_version()` (recomputes the hash
  from the DB row) and `_check_destination()` (workspace's active channel must equal the version's target).
- Rebinding a workspace to a different channel after approval blocks upload (tested).

## Data model (Milestone 1)

`workspaces`, `workspace_settings`, `youtube_accounts` (token *reference* only), `channel_authorizations`,
`video_packages`, `video_versions` (immutable), `approval_requests`, `approval_events` (append-only audit),
`publishing_jobs`, `jobs`, `app_settings`. Every channel-specific table carries `workspace_id`.
All timestamps are stored and returned as UTC (`UTCDateTime` type) and converted to the workspace's time zone in the UI.
