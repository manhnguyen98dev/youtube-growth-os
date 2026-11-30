# IMPLEMENTATION_STATUS

_Last updated: 2026-11-30 (Milestone 0 + 1)_

## Completed and tested
| Module | Evidence |
|---|---|
| Backend foundation: FastAPI, SQLAlchemy 2, Alembic, Pydantic Settings, JSON rotating logs with secret redaction | `tests/test_migrations.py`, `tests/test_units.py` |
| Alembic migration `0001` (upgrade from empty, downgrade, models ↔ migration agree) | SQLite + PostgreSQL 16 |
| Workspaces with per-channel market / language / TZ / priority / quota / AI budget, per-workspace settings | `tests/test_isolation.py` |
| YouTube account ↔ channel mapping (MOCK). Explicit channel choice; one channel cannot be mapped to two workspaces | `tests/test_isolation.py` |
| Row-level workspace isolation (read / alter / approve / upload / publish) | `test_workspace_a_cannot_read_alter_approve_or_publish_b` |
| Approval-state model: 17 states, immutable versions, SHA-256 content hash, append-only audit trail | `tests/test_approval_gate.py` |
| No upload/schedule/publish before explicit approval; system actors cannot approve | idem |
| Material change after approval → `approval_expired` | idem |
| Destination check before upload and before publish (+ read-back) | idem |
| Private upload → read-back → schedule/publish → verify (MOCK only) | `test_happy_path_private_upload_schedule_verify` |
| Global emergency pause blocks upload/publish; restart marks running jobs `interrupted` | idem |
| Desktop UI (Vue 3): Portfolio, Workspace, Approval Queue, Automation Center | Playwright run of approve → upload → schedule flow against the live API |
| Tauri 2 shell with tray (open / quit) | `cargo build` passes on Linux; **not yet built on Windows** |

Actual output: `docs/test-results-m1.txt` — 40 passed on SQLite, 40 passed on PostgreSQL 16.

## Tested against real YouTube vs. mocks
| Capability | Real YouTube | Mock |
|---|---|---|
| OAuth / channel listing | ❌ not implemented | ✅ |
| Private upload + read-back | ❌ | ✅ |
| Schedule / publish | ❌ | ✅ |
| Any public data (discovery, competitors) | ❌ not built yet | — |

## Known limitations
- No starter archive was supplied; nothing was audited/repaired.
- QA is a manual stand-in (`QA đạt` / `QA lỗi` buttons) until the QA engine (Milestone 5).
- Backend must be started separately; not yet a Tauri sidecar, no Windows startup, no tray pause (Milestone 8).
- No scheduler (APScheduler), discovery, AI providers, Telegram, vidIQ, ElevenLabs yet.
- Single local operator; `X-Actor` is taken from desktop config, not a login.
- Windows installer build script exists but has not been run on Windows.

## Credentials still required (when the matching milestone starts)
- Google Cloud project: YouTube Data API v3 key (discovery, M2) and OAuth 2.0 Desktop client ID/secret (upload, M6)
- Anthropic and/or Gemini API key (M2+), Telegram bot token + chat id (M8)
- vidIQ: only if an authorized API/export exists (M3); ElevenLabs API key (M5)

## Next steps — Milestone 2 (Market + competitor intelligence)
1. YouTube Data API client with persisted quota ledger (per-workspace + global search budget, no retry on quotaExceeded).
2. `channels`, `channel_snapshots`, `videos`, `video_snapshots`, `discovery_queries`, `discovery_runs`, `competitors`, `competitor_watchlists` migrations.
3. ISO-8601 duration parser, channel-age (≤ 90 days, UTC), `short_candidate`/`long_form_candidate` classifier, growth windows with `insufficient_history`.
4. Competitor discovery per workspace + outlier analysis (views/day, vs. channel median, vs. subscribers).
5. APScheduler with per-workspace schedules and global concurrency ceiling.
6. Market Explorer + Competitor Lab screens.

## Files (Milestone 1)
`backend/app/{config,db,models,errors,logging_setup,migrate,seed,main}.py`, `backend/app/services/*`,
`backend/app/integrations/youtube.py`, `backend/app/api/*`, `backend/alembic/versions/0001_*.py`, `backend/tests/*`,
`desktop/src/**`, `desktop/src-tauri/**`, `scripts/*.ps1`, `docs/*`, `.env.example`, `README.md`.
