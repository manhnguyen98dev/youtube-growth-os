# IMPLEMENTATION_STATUS

_Last updated: 2026-11-30 (Milestone 2)_

## Milestone 2 — Market + competitor intelligence (completed and tested)
| Module | Evidence |
|---|---|
| YouTube Data API v3 public-data client (API key, no OAuth/scraping), retries 5xx with backoff, never retries quotaExceeded, maps keyInvalid/commentsDisabled | `test_real_client_*` (httpx MockTransport) + real run below |
| Persisted quota ledger: global units/day (provider limit − reserve), global search.list/day, per-workspace units/day, Pacific quota day, "provider exhausted" flag survives restart | `test_search_budget_enforced_and_persisted`, `test_workspace_unit_budget`, `test_provider_quota_exceeded_is_not_retried`, `test_quota_day_is_pacific` |
| Migration `0002`: yt_channels, channel_snapshots, yt_videos, video_snapshots, discovery_runs, discovery_queries, competitors, competitor_watchlists, market_briefs, audience_insights, youtube_quota_ledger | `test_migrations.py` (SQLite + PostgreSQL 16) |
| Competitor discovery per workspace (seed topics × region × language), every query logged with ids + cost; rule-based classification direct/adjacent/format_reference/out_of_market with rationale; user classification is never overwritten | `test_discovery_*`, `test_user_classification_survives_rediscovery_and_watchlist`, `test_independent_discovery_per_workspace_same_channel` |
| Manual competitor add by UC id / @handle / URL; watchlists; dismiss | `test_manual_competitor_by_handle` |
| Snapshots + refresh; growth windows 24h/48h/7d/30d only with enough history (`insufficient_history` otherwise); acceleration needs 3 points | `test_refresh_creates_second_snapshot_and_growth`, unit tests |
| ISO-8601 durations, channel age (UTC, ≤ 90 days, unknown never qualifies), short/long *candidate* classifier that never claims high confidence for Shorts | `test_analytics_units.py` |
| Outlier analysis: views/day vs. the channel's own median **within the same format**, views/subscriber, approximate like/view; formula + baseline size stored | unit + corpus tests |
| Pattern mining ranked by outlier association across distinct channels (not raw frequency); Vietnamese uses 2–3 syllable n-grams | `test_rank_terms_prefers_outliers_over_frequency`, `test_vietnamese_terms_use_syllable_ngrams` |
| Market brief (deterministic, no AI): format mix + separate Shorts/long benchmarks, saturation (HHI), evergreen/trend and search/recommendation heuristics (labelled), candidate content pillars, opportunity backlog per format with 4 visible score components, competitor shortlist | `test_market_analysis_brief_and_audience_insights` |
| Audience insights: observed (public comment questions, top 20 by likes, with video link) vs computed; no AI hypotheses stored | idem |
| Workspace isolation for all research records | `test_workspace_isolation_for_research` |
| APScheduler: per-workspace refresh interval (`competitor_refresh_hours`, default 24), global concurrency ceiling, skips when paused / no competitors, coalesce after restart | `test_scheduler_registers_per_workspace_jobs_and_respects_pause` |
| Desktop: Market Explorer, Competitor Lab (competitors + detail + outlier videos), Automation Center quota/scheduler panels | Playwright demo `demo-m2.mp4` against the live API with real YouTube data |

Actual output: `docs/test-results-m2.txt` — 85 passed on SQLite, 85 passed on PostgreSQL 16, plus the real-API run.

### Real YouTube vs. mock (M2)
- **Tested with the real YouTube Data API** (user's key from the cloud environment): search.list, channels.list, playlistItems.list, videos.list, commentThreads.list.
- Automated tests use `MockYouTubeData` only (forced via `YOUTUBE_DATA_PROVIDER=mock` in tests).

### M2 known limitations
- No AI layer yet (no Claude/Gemini key): pillars are computed term groups, not named themes; `ai_status=not_configured`.
- Growth rates need snapshots hours/days apart; the first day shows `insufficient_history` by design.
- Thumbnails (i.ytimg.com) are blocked inside the cloud sandbox; they load normally on a normal PC.
- Language detection for competitors uses API language fields, then a small heuristic.
- No embeddings/clustering yet (spec §9) — term-based grouping only; niche growth tracking across days arrives with repeated scans.
- Transcripts not collected (no compliant method configured).

## Milestone 1 (previous)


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

## Next steps — Milestone 3 (Keyword Lab)
1. Candidate keywords/hashtags from M2 terms, hashtags and audience questions.
2. 10-result search relevance audit (search.list, 100 units each — needs a budget plan), same_topic scoring, > 5/10 pass rule, provisional when < 10 results.
3. vidIQ adapter (mock + real-connection status; never fabricate metrics).
4. Keyword Lab screen.

## (Done) Former M2 plan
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
