# IMPLEMENTATION_STATUS

_Last updated: 2026-12-01 (Milestone 4)_

## Milestone 4 — Channel Launch Studio (completed and tested)
| Module | Evidence |
|---|---|
| Migration `0004`: channel_plans (versioned, never overwritten), content_ideas, launch_checklist_items | `test_migrations.py` (SQLite + PostgreSQL 16) |
| Deterministic plan generator (`deterministic_v1`, `ai_status=not_configured`) built only from collected evidence: latest market brief, keyword audits, audience questions, competitors; inputs + fingerprint stored | `test_generate_full_plan_from_evidence`, `test_plan_requires_market_brief` |
| Positioning statement, audience promise, segment, heuristic differentiator; disclaimer that channel keywords don't decide classification/recommendation | idem |
| Channel name candidates with rationale; token-based look-alike check against competitor names (`too_similar` / `contains_competitor_name`); app never registers names | `test_name_candidates_flag_competitor_lookalikes` |
| Description draft (≤ 1000 chars) and channel keywords field (≤ 500 chars) using only PASSED/provisional keywords; failed keywords become explicit exclusions | `test_validated_keywords_drive_channel_keywords_and_exclusions` |
| Content pillars (brief pillars → validated keywords → seed topics, generic words filtered), playlists per pillar, visual identity + thumbnail system brief with outlier references | `test_generate_full_plan_from_evidence` |
| Cadence + Shorts/long-form backlog split from workspace strategy (long_form 24/6, shorts 6/24, mixed 15/15) | `test_strategy_controls_backlog_split` |
| First 30 ideas: audience/insight, pillar, primary + secondary keywords with validation state, competitor reference videos, winning pattern, evidence + confidence, format/duration/language, adaptation plan (no copying), effort + assets; proven patterns ranked first; everything else labelled `experiment` | `test_thirty_ideas_are_evidence_linked_and_formats_separate` |
| Idempotent generate (same evidence → same plan; `force` → new version), history, user edits stored separately from generated text, accept (archives previous accepted) | `test_generate_is_idempotent_and_versioned`, `test_user_edits_and_acceptance` |
| User-controlled setup checklist (13 steps with YouTube/Studio links), done-by/at recorded; idea status proposed/selected/rejected; manual ideas are always experiments | `test_checklist_and_idea_status`, `test_manual_idea_is_an_experiment` |
| Workspace isolation + local token on writes | `test_workspace_isolation`, `test_writes_need_local_token` |
| Desktop Channel Launch Studio (plan / 30 ideas / checklist tabs) | Playwright demo `demo-m4.mp4` on real data |

Actual output: `docs/test-results-m4.txt` — 122 passed on SQLite and on PostgreSQL 16, plus the real-data run.

### M4 known limitations
- No AI key yet: texts are templates filled with evidence; working titles can read awkwardly (e.g. adjectives as topics in English) and must be rewritten by the user. Adding a Gemini/Claude key later only rewrites copy; evidence links stay.
- Quality depends on the competitor corpus: the "History in 60 Seconds" demo corpus has few Shorts outliers, so 27/30 of its ideas are experiments (shown honestly).
- Name check only compares with discovered competitors; no handle/trademark lookup.
- Durations are medians of reference videos, clamped to 15–60 s (Shorts) and 5–30 min (long-form).

## Milestone 3 — Keyword Lab (completed and tested)
| Module | Evidence |
|---|---|
| Migration `0003`: keyword_candidates, keyword_sources, keyword_search_audits, keyword_search_results, vidiq_keyword_metrics | `test_migrations.py` (SQLite + PostgreSQL 16) |
| Candidate generation from the latest market brief: repeated competitor terms, hashtags on breakout videos, public competitor tags (≥ 2 channels), seed topics, links to real audience questions; generic words filtered; normalized + deduped with original variants kept | `test_generate_candidates_from_evidence`, `test_manual_keyword_normalization_dedupes`, `test_keyword_worthiness_filters_generic_terms` |
| 10-result relevance audit via official search.list (region + language recorded, unpersonalized) + videos.list for full descriptions; rules_v1 classifier same_topic / related_topic / not_relevant / uncertain with a reason per result | `test_classifier_rules`, `test_hashtag_found_only_in_full_description` |
| Score = same_topic / 10 × 10; pass when score > threshold (default 5, workspace setting `keyword_relevance_threshold`); < 10 results = provisional, never extrapolated; related never counted as same | `test_relevance_score_formula_and_threshold`, `test_fewer_than_ten_results_is_provisional_not_extrapolated`, `test_related_results_do_not_count_as_same_topic`, `test_threshold_is_configurable` |
| Full audit history kept (all 10 ids/urls/classifications per run) | `test_history_is_kept_on_revalidation` |
| vidIQ: re-score only after a YouTube pass; mock provider + user CSV export import; missing metrics stay unavailable; direct API reported `not_connected` | `test_vidiq_*` |
| Transparent final ranking: 5 components (relevance 40, vidIQ demand 20, vidIQ low competition 10, competitor outliers 20, audience fit 10); missing data lowers coverage instead of counting as 0 | `test_vidiq_not_found_is_unavailable_not_zero` |
| Quota budget + workspace isolation for keywords | `test_validation_respects_search_budget`, `test_keyword_isolation` |
| Desktop Keyword Lab: candidates, filters (> 5/10), 10-result audit view, score components, vidIQ import | Playwright demo `demo-m3.mp4` with real YouTube results |

Actual output: `docs/test-results-m3.txt` — 108 passed on SQLite and on PostgreSQL 16, plus the real-API run.

### M3 known limitations
- Relevance classifier is deterministic text matching (rules_v1); no AI second opinion yet (no AI key). Borderline titles may be misjudged; every decision shows its reason.
- Each audit costs ~101 quota units, so validation is manual/batched (default 5 per click); no automatic periodic re-validation yet.
- vidIQ has no verified official API here: only CSV export import (or mock). No vidIQ data was used in the demo.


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

## Next steps — Milestone 5 (Content planner and production)
1. Move selected ideas into production items; script/outline workflow (template-based until an AI key exists).
2. Asset checklist and manual-task handling for unsupported tools; assembly + QA checks.
3. Keep ideas evidence-linked through production.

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
