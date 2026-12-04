# IMPLEMENTATION_STATUS

_Last updated: 2026-12-01 (Milestone 5)_

## Milestone 5 — Content planner and production (completed and tested)
| Module | Evidence |
|---|---|
| Migration `0005`: production_templates, production_projects, production_stages, production_tasks, production_assets, production_qa_runs; `content_ideas.planned_for` | `test_migrations.py` (SQLite + PostgreSQL 16) |
| Content Planner: selected ideas get publish slots from the plan cadence (7 / per-week days, per format), manual reschedule/clear, existing slots never moved, pipeline progress shown per idea | `test_planner_schedules_selected_ideas_by_cadence` |
| Production templates per format derived from market-brief outliers (hook type, section structure + weights, pacing heuristic, title patterns, thumbnail principles); references kept as provenance (`use: pattern_only`) | `test_new_project_creates_16_stages_template_and_honest_manual_tasks` |
| 16-stage pipeline with explicit status (pending / waiting_for_manual_action / done / skipped / failed) and dependencies; edits invalidate downstream stages; project status derived from stages | idem, `test_full_pipeline_to_approval_queue` |
| Research brief = evidence snapshot of the idea; ≥ 1 user source required (YouTube links rejected as sources) | `test_script_and_source_validation` |
| Script = template skeleton with `[VIẾT: …]` placeholders (no AI); only "ready" without placeholders counts; revision counter; shot list with visual prompts per section | idem |
| Voice-over: local espeak-ng draft (marked AI/synthetic, exact per-section timing) or a manual task with the exact script (ElevenLabs not connected); imported voice always wins | `test_full_pipeline_to_approval_queue`, `test_manual_voice_and_visual_tasks_when_no_provider` |
| Visuals / music: human task cards with prompts + drop folder; music is the only skippable step; "check" never marks done without files; optional local text cards labelled as placeholders | idem |
| Drop-folder import (`inbox/{voiceover,visuals,music,thumbnail}`), `s1_`… names map to script sections, sha256 dedupe, files moved to `_imported`; multipart upload; scheduler job scans every 60 s | `test_inbox_drop_folder_import_with_section_mapping_and_dedupe` |
| Provenance on every asset: sha256, size, duration, resolution, origin, licence, AI flag, original filename, section | all asset tests |
| Captions (SRT from exact or estimated timing), FFmpeg assembly (1080×1920 / 1920×1080, 30 fps, voice loudnorm −14 LUFS, music bed + limiter, burned captions default on Shorts), thumbnail 1280×720 | `test_full_pipeline_to_approval_queue`, `test_media_helpers` |
| SEO draft: title ≤ 100, hook + summary, chapters for long-form (first 0:00, ≥ 3, ≥ 10 s apart), sources, passed hashtags, tags ≤ 500, category 27; user overrides kept separately | `test_long_form_seo_chapters_and_no_caption_burn` |
| QA technical (sha256 integrity, full decode, resolution, duration, audio, loudness, true peak, black frames, subtitles, inputs intact, thumbnail), editorial (placeholders, sources, title, originality, hook, repetition, claims vs sources, pacing, human fact-check), rights (music licence, provenance, no competitor media, synthetic disclosure, human rights confirmation); append-only reports | `test_full_pipeline_to_approval_queue`, `test_tampered_render_fails_technical_qa` |
| Confirmations only by a human actor (system/scheduler/AI refused) | `test_full_pipeline_to_approval_queue` |
| Package stage: immutable VideoPackage version with render/thumbnail sha256, evidence links, disclosure; record QA + submit to the M1 approval gate; later edits create a new version and require fresh confirmations | idem |
| Workspace isolation + local token | `test_workspace_isolation_and_token` |
| Desktop Content Planner + Production Studio (tasks, sources & script, assets, video & thumbnail, SEO, QA) | Playwright demo `demo-m5.mp4` on the demo DB |

Real run (demo DB, workspace "Khoa Học Dễ Hiểu"): Short "Bí ẩn phía sau hố đen" went from idea to `awaiting_approval` in ≈ 20 s of processing after the script was written (28.9 s video, −16.5 LUFS, all technical checks passed); a second Short was produced live in the UI demo. Actual output: `docs/test-results-m5.txt`.

### M5 addendum — Settings, ElevenLabs voice, real photos (2026-12-01)
| Module | Evidence |
|---|---|
| Settings screen: shared credentials (YouTube, ElevenLabs, Pexels, Gemini, Claude, Telegram) stored in the OS credential store (Windows Credential Manager via `keyring`; dev-only 0600 file when no OS store); env var wins; values never returned/logged/stored in the DB; cheap read-only "test" per key | `test_secrets_are_stored_but_never_returned`, `test_environment_variable_wins`, `test_workspace_settings_reject_secrets` |
| ElevenLabs voice per workspace (voice + model), per-section TTS with exact timing, cache by (voice, model, text) so unchanged sentences are never billed twice, billed characters + request ids in provenance, voice change regenerates projects still in production, errors fail the stage (no fake success), missing key → manual task with reason | `test_elevenlabs_*` (fake client) |
| Real photos/footage: NASA Image and Video Library (no key) and Pexels (key) search inside Production Studio, import re-resolved by id server-side, download host allowlist (nasa.gov / pexels.com), licence + author + source URL in provenance, copyright hint warnings, image credits added to the description | `test_stock_*`, real NASA run |
| Render: pictures with another aspect ratio are fitted over a blurred fill (no black bars, no cropping) | demo |

Real run: Short "Mặt trời hoạt động thế nào?" with 4 real NASA SDO images → `video-mau-mat-troi-anh-nasa.mp4` (demo `demo-m5b.mp4`). 141 tests pass on SQLite and PostgreSQL 16.
**ElevenLabs verified with the user's real key (2026-12-01):** key test (Creator plan), 28 voices listed incl. Vietnamese professional voices, channel voice "Minh Sơn – Thuyết minh & Review" set → Short "Mặt trời" re-voiced (289 characters, eleven_multilingual_v2, 18.0 s, −16.5 LUFS) and re-rendered in 15 s → `video-mau-mat-troi-elevenlabs.mp4`.
**Pexels not yet tested:** no PEXELS_API_KEY in the cloud session and api.pexels.com blocked by the network policy.

### M5 known limitations
- No AI key: the script is a skeleton the user writes; facts are not checked automatically (the user confirms).
- The espeak-ng voice is a robotic local draft for timing only; replace it with a real recording/ElevenLabs before publishing. ElevenLabs, Google Flow, music libraries have no tested integration — they are manual tasks.
- Local text cards are placeholders, not finished visuals; the auto thumbnail is plain text unless you supply an image.
- Windows: FFmpeg/espeak-ng must be bundled (planned for M8); paths are configurable (`FFMPEG_PATH`, `FFPROBE_PATH`, `ESPEAK_PATH`, `MEDIA_DIR`).
- Rendering runs in the API request (fine for Shorts; long videos will move to a background job).
- The target channel is still the mock mapping until real OAuth (M6). Nothing is uploaded.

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
- Manual `QA đạt` / `QA lỗi` buttons remain for packages created outside Production Studio.
- Backend must be started separately; not yet a Tauri sidecar, no Windows startup, no tray pause (Milestone 8).
- No scheduler (APScheduler), discovery, AI providers, Telegram, vidIQ, ElevenLabs yet.
- Single local operator; `X-Actor` is taken from desktop config, not a login.
- Windows installer build script exists but has not been run on Windows.

## Credentials still required (when the matching milestone starts)
- Google Cloud project: YouTube Data API v3 key (discovery, M2) and OAuth 2.0 Desktop client ID/secret (upload, M6)
- Anthropic and/or Gemini API key (M2+), Telegram bot token + chat id (M8)
- vidIQ: only if an authorized API/export exists (M3); ElevenLabs API key (M5)

## Next steps — Milestone 6 (YouTube publishing)
1. Real OAuth 2.0 desktop flow (needs the user's Google Cloud OAuth client) replacing the mock channel mapping.
2. Resumable private upload of the approved package version, thumbnail, captions; read-back verification.
3. Schedule/publish only through the approval gate; retries, quota accounting, idempotency.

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

### M5 fix — giọng ElevenLabs tiếng Việt (2026-12-01)
- Nguyên nhân giọng "máy": model `eleven_multilingual_v2` không hỗ trợ tiếng Việt, và mỗi đoạn được đọc riêng nên ngữ điệu bị ngắt.
- Nay: đọc danh sách model thật từ `/v1/models`, tự chọn model hỗ trợ ngôn ngữ của kênh (ưu tiên eleven_v4 → v3 → …), luôn gửi `language_code`.
- Cả kịch bản đọc trong một request `/with-timestamps`; mốc thời gian từng đoạn lấy từ alignment theo ký tự (chính xác). Cache theo (giọng, model, ngôn ngữ, văn bản).
- Kênh có thể để "Tự chọn model tốt nhất" (mặc định) hoặc chọn model cụ thể; model không hỗ trợ ngôn ngữ sẽ tự đổi và ghi `model_requested` vào provenance.
- Đã kiểm tra thật: dự án 4, giọng Minh Sơn, eleven_v4, 130 ký tự, 1 request.

## Milestone 6 — Approval and publishing (in progress, 2026-12-01)
| Done | Test |
|---|---|
| Google OAuth device flow ("TVs and Limited Input devices" client): app shows a code, user enters it at google.com/device; scope `youtube` + `openid email`; refresh token stored in the OS credential store under `token:google:<sub>`, never returned or written to the DB | `test_device_flow_stores_refresh_token_never_returns_it` |
| Real `GoogleYouTubeGateway`: channels.list mine, resumable upload (8 MB chunks, resume from `Range` after a broken chunk, 5 retries), private + `containsSyntheticMedia` + language/category, thumbnails.set (failure = warning), videos.list read-back, videos.update status carrying over all mutable fields | `test_connect_real_channel_upload_private_resume_and_schedule` (fake YouTube server via httpx.MockTransport) |
| Publisher: channel of a mock mapping can never be used with the real gateway; read-back channel/privacy/upload status checked; unaudited-project lock to private reported in plain words; all calls written to the quota ledger (insert 1600, update 50, thumbnail 50) | `test_readback_on_other_channel_fails`, `test_unaudited_project_keeps_video_private`, `test_mock_mapping_cannot_be_used_with_real_gateway` |
| UI: Workspace page connects a Google account with the device code, upload progress bar, job results with YouTube Studio link | vue-tsc |

**Verified for real 2026-12-01:** device flow with the user's client (account manhnt198, channel "Mạnh Hoàng Sport" UCbYBcvw8iNDSmU7De1xYtKw) mapped to workspace 1; project "Mặt trời hoạt động thế nào?" confirmations + approval recorded on the user's explicit written confirmation in chat (quoted in the approval note); private upload succeeded (video sG7tBO-cUFw, 1 request, ~3 s), read-back channel + privacy = private matched. Thumbnail refused 403 (channel not phone-verified) → recorded as a warning. Public/scheduled release NOT tested (needs user approval + YouTube API audit).
Known limit: Google keeps videos uploaded through an unaudited API project private; public/scheduled release needs the YouTube API audit.

## Milestone 7 — Audience insights and learning (done 2026-12-01)
| Done | Test |
|---|---|
| Comment collection (competitor top videos + own uploads) through commentThreads.list with replies; no author names/avatars/channels stored; excerpts ≤300 chars; raw comments deleted after 90 days | `tests/test_audience.py` |
| Classification (request, objection, confusion, question, praise, other) and themes from shared terms that also appear in video titles or validated keywords; fallback grouping by video; clusters need ≥2 comments or ≥20 likes | same |
| Cluster → video idea with evidence (exact quotes + comment links); pinned-comment suggestion | same |
| Reply assistant is draft-only: templates with `[ ... ]` placeholders, approval needs a human actor and no placeholders, nothing is ever posted (the `youtube.force-ssl` scope is not requested) | same |
| Learning: own video stats (public API), Studio CSV import (en/vi column names) for CTR/retention, per-pillar/template comparison with confidence (≥3 videos, ≥2 per group); only medium/high confidence feeds the planner and template choice | same |

**Verified for real:** 289 real competitor comments read for "History in 60 Seconds" (8 quota units). Own-channel run on "Mạnh Hoàng Sport" after the quota reset (2026-12-01 15:11 VN): works end to end (2 units each), but the channel has no public videos yet; YouTube answers 404 playlistNotFound for that case, now handled as "no public videos" with a plain message (`test_channel_without_public_videos_is_not_an_error`). Private uploads cannot be read with the API key.

## Milestone 8 — Notifications, background operation, Windows installer (done 2026-12-01)
| Done | Test |
|---|---|
| Telegram (notification only, never approval): bot token in the credential store, chat found via getUpdates after the user presses Start, test message; event messages for submitted/expired/uploaded/failed/scheduled/published/verified (cursor-based, no backlog flood, HTML-escaped titles); daily portfolio report at the chosen local time, once per day | `tests/test_ops.py` (fake Telegram server) |
| Background jobs: notifications every 2 min, own stats daily 15:20, own comments weekly (Mon 15:40), SQLite backup 03:00 keeping 7; all skip when paused | `test_scheduler_registers_m8_jobs` |
| Restart recovery: running comment/research runs and interrupted uploads are marked as such; an upload cut by a crash moves the package to `upload_failed` with a "check YouTube Studio first" note | `test_restart_recovery_marks_interrupted_upload` |
| Backups: SQLite online backup API, keep newest 7, also taken before every schema migration on app start | `test_backup_keeps_seven` |
| Desktop runtime `app/serve.py`: per-user data dir (%LOCALAPPDATA%\YouTubeGrowthOS), refuses the default token, migrates, binds 127.0.0.1, exits if the desktop shell dies, graceful `/api/system/shutdown` | `test_serve_refuses_default_token`; PyInstaller build run on Linux (health, migrate, shutdown) |
| Tauri shell: starts the PyInstaller sidecar with a random token per launch, restarts it on crash (back-off, max 5), tray (open, pause all, start with Windows, quit), close-to-tray, single instance, autostart enabled on first run with `--hidden` | built and run under Xvfb on Linux: backend starts, killed backend restarts, force-killed shell leaves no backend behind |
| Windows installer: `.github/workflows/windows-installer.yml` builds the sidecar, smoke-tests it, bundles ffmpeg (GPL build with libx264), builds NSIS .exe + .msi | green on GitHub windows-latest 2026-12-01 (run 46689556106): backend tests pass on Windows, sidecar starts + migrates + answers /health, installer built. One Windows-only bug found and fixed (SQLite backup connections not closed) |

Not verified: real Telegram delivery (api.telegram.org is blocked from the cloud dev machine), installing and running the installer on the user's PC, close-to-tray and autostart on real Windows. Installer is unsigned (SmartScreen warning).

## Music-playlist template (0.9.0, 2026-12-03)
Goal: Vietnamese AI-music channel (see research + channel plan docs). Songs are made by the user in Suno (no
official API, so never automated or logged into) and saved into a folder on the PC.
- `models_music.py` + migration 0007: `music_assets` (songs/background images copied into media, sha256-deduped,
  per-song rights confirmation by the user) and `music_playlists` (order, options, render, chapters, SEO, Shorts).
- `services/music.py`: folder setting per workspace (AppSetting `music_inbox_ws<id>`), scan (also every
  inbox-scan tick; cheap name+size check before hashing), ID3 title or cleaned file name, `.txt` sidecar = lyrics;
  Suno prompt presets (chill buồn, lofi ngủ, dân ca lofi, bolero, xuân); auto-pick playlist by style and least-used;
  render in a background thread: crossfaded + loudnorm (-14 LUFS) audio, still background decoded once + waveform +
  now-playing title, 1080p; thumbnail; chapters/timestamps in the description; 9:16 Shorts from ~35 % into a song;
  submit to the normal approval queue (synthetic disclosure on, category Music). Submission is refused until every
  song's rights are confirmed and the render matches the current playlist (signature). Restart marks unfinished
  renders failed.
- Render speed (4 cloud cores): ~0.27x real time (a 65-min playlist ≈ 17 min).
- UI: `views/Music.vue` (sidebar "Playlist nhạc"): library, Suno prompts, playlists.
- Tests: `tests/test_music.py` (real FFmpeg).

## Animated 2D scenes for playlists (0.10.0, 2026-12-04)
- `services/scenes.py` (Pillow, procedural, no external art): 5 flat 2D scenes (rainy city night, starry hills,
  countryside sunset, Tết apricot + lanterns, lofi room) with seamless 12 s motion loops (rain, petals, twinkling
  stars + shooting star, birds, steam, fireflies, swaying lanterns). Scene is picked per song from title/lyrics
  keywords, else rotated by style, never the same drawn scene twice in a row; user can override per song.
- A picture with the same file name as a song (or chosen in "Hình ảnh từng bài") replaces the drawing and gets a
  slow breathing zoom + the particle layer. Per-song copy-paste 2D illustration prompts (no text/logos/real people).
- Fonts (OFL, bundled in `app/assets/fonts`): Be Vietnam Pro (titles/UI), Dancing Script (channel name), Pacifico.
  Frosted now-playing card with waveform inside it, channel mark; option `brand` (else the connected channel title).
- Video: one cached loop per song (`<playlist dir>/loops/`, key includes SCENE_VERSION), chained `xfade` at chapter
  starts; option `visual` = scenes | classic (old single background). Shorts use a vertical scene loop.
  Thumbnail: first song's scene + large title. Speed ≈0.25x real time + ~5 s per song for loops.
- Migration 0008 adds `music_assets.scene`, `image_id`. Endpoint `GET /api/music/scenes/{key}/preview.jpg`.

## "Điện ảnh" look for playlists (0.11.0, 2026-12-04)
- Why: compared with the top VN chill-playlist channels (16 thumbnails, 1.5–8.8M views), the flat 2D scenes looked
  clip-art. Those channels use one cinematic real-looking photo, film grain, serif-italic titles, a numbered tracklist
  and a music-player bar.
- `services/cinema.py`: grades the user's photo (cover-fit, desaturate, darken, cool shadows, vignette), 12 s loop
  with slow push-in, floating dust or rain, film grain (ffmpeg `noise` in the loop encode); overlay with channel name,
  date, "ĐANG PHÁT 03 / 18", song title in Playfair Display Italic, player rail, song length and prev/pause/next.
  The moving parts (progress fill, knob, elapsed time) are FFmpeg overlays over the whole video (`_player_filters`).
- Thumbnail: date, big serif-italic title (option `thumb_title`, default first song), subtitle (`thumb_sub`),
  channel name, numbered tracklist in two rows, inset frame. Shorts use the same look with a 0→100 % bar.
- Picture: song's own picture, else the playlist picture (`background_id`), else the drawn scene. `photo_prompt` per
  playlist for the user's image tool. `visual` = cinema (default) | scenes | classic.
- Speed (cloud): ~18 s per song loop + ~0.5x real time for the video; static grain + crf 24 keeps it ~2.7 Mbps (65 min ≈ 1.3 GB).

## In-app updates (0.12.0, 2026-12-04)
- `tauri-plugin-updater`: Rust commands `update_check` / `update_install` (download, stop the backend sidecar so
  its files can be replaced, run the NSIS installer in passive mode, restart). `components/UpdateBanner.vue` checks
  8 s after start and every 6 h and shows "Có bản mới … Cập nhật".
- Feed: `https://github.com/manhnguyen98dev/youtube-growth-os-releases/releases/latest/download/latest.json`
  (public repo with only installers + latest.json; the code repo stays private). Updates are signed (minisign);
  the key pair is generated once by CI itself (first run that has RELEASES_TOKEN) and saved only as repo secrets
  TAURI_SIGNING_PRIVATE_KEY / _PASSWORD / TAURI_UPDATER_PUBKEY; the build injects the public key into tauri.conf.json
  (committed value is a placeholder). Lose the key and users must reinstall by hand once with a new key.
- CI: RELEASES_TOKEN = fine-grained PAT with Contents: write on the releases repo and Secrets: write on this repo.
  Without the key the installer still builds, without update files. On main it creates/updates release v<version>
  with `YouTubeGrowthOS_<ver>_x64-setup.exe` + `latest.json` (notes from RELEASE_NOTES.md). Bump the version for
  every release, or installed apps will not see it.

## 0.13.0 — "Kênh mới" (research first) and per-channel account profiles (2026-12-04)
- Workspace status `draft`: a channel being researched. The scheduler and notifications only run `active` workspaces.
- `desktop/src/views/NewChannel.vue` (`/new-channel`): topics + market → create draft → discover competitors → analyze market →
  generate keywords → channel plan → pick name (YouTube channel-search link per name), description, tags → "Tạo kênh"
  (accepts the plan, renames the workspace, sets it active) → Google/YouTube checklist + account profile.
- Launch plan: music niches (`launch.is_music`) get music names/positioning/description from the typed topics; channel
  keywords fall back to the typed topics (status `unvalidated`) when no keyword has been validated; draft label is never
  suggested as a name. Checklist adds gmail, backup_manager, recovery.
- `api/account_routes.py`: GET/PUT `/workspaces/{id}/account-profile` (WorkspaceSetting `account_profile`; strict model,
  no password field) and GET `/accounts/overview` (all channels, missing items, emails used by several channels).
  UI: `components/AccountProfile.vue` (wizard + channel page) and `views/Accounts.vue` ("Tài khoản & email").
- Not automated on purpose: creating Gmail accounts (Google forbids automated sign-up) and channel permissions (no YouTube API).
- Settings shows the installed version and a "Kiểm tra cập nhật" button that shows the updater's error text.
