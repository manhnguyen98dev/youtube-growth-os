# Gap analysis — Handoff V2.0 vs. repository (Milestone 0)

Starter archive `youtube_trend_hunter_v2.zip` was **not attached**, so there was nothing to audit or repair.
Everything below was built from scratch in this repo. Legend: `existing` (done + tested), `partial`,
`missing`, `blocked` (needs user credentials/API), `not supported` (no compliant way exists).

| Area (spec §) | Status | Notes |
|---|---|---|
| Starter audit (§18, §20 first action) | n/a | No archive supplied |
| Modular monolith: FastAPI, SQLAlchemy 2, Alembic, Pydantic Settings (§4) | existing | `backend/` |
| SQLite dev/test + PostgreSQL prod (§4, §16) | existing | Same 40 tests pass on both (PostgreSQL 16) |
| Alembic migrations, no `create_all` (§13) | existing | `0001`; `alembic check` = no drift |
| Structured rotating logs + secret redaction (§4, §17) | existing | JSON logs, `logs/growth_os.log`, redaction tested |
| Bind 127.0.0.1 + local auth token on writes (§14, §17) | existing | `X-Local-Token` |
| Workspaces / channel_workspaces (§20.3, §29) | existing | Per-channel market, language, TZ, priority, quota, AI budget |
| youtube_accounts + channel_authorizations (§29) | existing (mock) | Explicit channel choice; one channel ↔ one workspace (partial unique index) |
| Real Google OAuth / YouTube Data API (§26.3) | blocked | Needs user's OAuth client + authorized channel (Milestone 6) |
| Row-level workspace isolation + leakage tests (§29, §32.15) | existing | Cross-workspace ids return 404 |
| Approval-state model, immutable versions, content hash (§20.2, §26) | existing | All 17 states; version-specific approval |
| Approval expiry on material change (§32.10) | existing | Title/description/tags/video/thumbnail/visibility/schedule |
| Destination check before upload and publish (§32.11) | existing | Workspace auth == version target == approval target == read-back |
| Private upload + read-back (§32.12) | existing (mock only) | Every record flagged `is_mock` |
| Global emergency pause (§31) | partial | Blocks upload/publish; discovery/AI jobs don't exist yet |
| Restart recovery (§15, §31) | partial | Running jobs → `interrupted`; no scheduler yet |
| Desktop shell Tauri 2 + Vue 3 (§4, §28) | partial | Portfolio, Workspace, Approval Queue, Automation; tray open/quit. Backend still started separately |
| Discovery engine, snapshots, growth, Shorts classifier (§6–7) | missing | Milestone 2 |
| Niche clustering, opportunity scoring (§8–9) | missing | Milestone 2–3 |
| Market/audience, competitor intelligence (§21–22) | missing | Milestone 2 |
| Keyword Lab, 10-result audit, vidIQ (§23) | missing / blocked | vidIQ needs an authorized API/export |
| Channel Launch Studio (§24) | missing | Milestone 4 |
| Content planner + production pipeline (§25) | missing | Milestone 5 |
| ElevenLabs voice (§25.2) | blocked | Needs user's API key |
| Google Flow (§25.2) | not supported (API) | Will be a manual task hand-off, never browser automation |
| Comment insights, draft-only replies (§27) | missing | Milestone 7 |
| AI providers Claude/Gemini + cost caps (§10) | missing | Keys optional; caps to be enforced before any call |
| Telegram reports (§11) | missing | Milestone 8 |
| Scheduler (APScheduler), Windows startup, installer (§15) | missing | Milestone 8 (build script exists, untested on Windows) |
