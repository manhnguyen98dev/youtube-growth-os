# Local API (Milestone 1)

Base URL `http://127.0.0.1:8765`. Interactive OpenAPI docs: `http://127.0.0.1:8765/docs`.
All write requests need header `X-Local-Token: <LOCAL_API_TOKEN>`; `X-Actor` names the human operator (audit trail).
Errors: `{"error": {"code": "...", "message": "...", "details": {...}}}`. Lists accept `limit` / `offset`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness + DB check |
| GET/POST | `/api/workspaces` | List / create channel workspaces |
| GET/PATCH | `/api/workspaces/{id}` | Read / update workspace |
| GET/PUT | `/api/workspaces/{id}/settings` | Per-channel settings (secrets rejected) |
| GET | `/api/integrations/youtube/accounts` | Authorized accounts + their channels (mock fixtures now) |
| POST/DELETE | `/api/workspaces/{id}/connect-youtube` | Map / unmap the workspace to one explicit channel |
| GET/POST | `/api/workspaces/{id}/packages` | Video packages |
| GET | `/api/workspaces/{id}/packages/{pid}` | Package with current version |
| GET/POST | `/api/workspaces/{id}/packages/{pid}/versions` | Immutable versions (POST = new version; expires approvals) |
| POST | `/api/workspaces/{id}/packages/{pid}/transition` | Only research_ready / production_in_progress / cancelled |
| POST | `/api/workspaces/{id}/packages/{pid}/qa` | Record QA result (stand-in until M5) |
| POST | `/api/workspaces/{id}/packages/{pid}/submit` | Submit qa_passed package for approval |
| POST | `/api/workspaces/{id}/packages/{pid}/upload-private` | Private upload (approved only) |
| GET | `/api/workspaces/{id}/events` | Audit trail |
| GET | `/api/workspaces/{id}/publishing` | Upload / publish jobs incl. read-back |
| GET | `/api/approvals?status=pending&workspace_id=` | Portfolio approval queue |
| GET | `/api/approvals/{id}?workspace_id=` | Approval detail (scoped) |
| POST | `/api/approvals/{id}/approve` | Body: workspace_id, version_id, content_hash, target_channel_id |
| POST | `/api/approvals/{id}/reject` · `/request-changes` | Body: workspace_id, note |
| POST | `/api/approvals/{id}/upload-private` | Body: workspace_id |
| POST | `/api/publishing/{package_id}/schedule` | Apply approved visibility / schedule, then verify |
| GET | `/api/portfolio/summary` | Per-channel counts for the portfolio screen |
| GET | `/api/system/status` | Pause flag, DB type, provider configuration |
| POST | `/api/system/pause` · `/resume` | Global emergency pause |
| GET | `/api/jobs` | Job history |


## Milestone 2 — research
| Method | Path | Notes |
|---|---|---|
| GET | /api/research/status | data source (real/mock), quota summary, scheduler |
| GET | /api/usage/youtube-quota | persisted quota ledger summary (Pacific day) |
| POST | /api/workspaces/{id}/competitors/discover | body: queries?, max_queries, channels_per_run, videos_per_channel, published_within_days, order |
| POST | /api/workspaces/{id}/competitors/refresh | new snapshots + new uploads |
| GET/POST | /api/workspaces/{id}/competitors | list / add manually (UC id, @handle, URL) |
| GET/PATCH | /api/workspaces/{id}/competitors/{cid} | detail with growth + videos / classification, status, watchlist |
| GET/POST | /api/workspaces/{id}/watchlists | |
| GET | /api/workspaces/{id}/videos | corpus with outlier metrics; format, outliers_only, sort |
| GET | /api/workspaces/{id}/discovery/runs[/{run_id}] | run history incl. every query |
| POST | /api/workspaces/{id}/market/analyze | builds a market brief (+ comment questions) |
| GET | /api/workspaces/{id}/market/briefs[/latest or /{bid}] | |
| GET | /api/workspaces/{id}/audience-insights | kind=observed or computed |
| GET | /api/scheduler · POST /api/scheduler/sync | |

Workspace settings used: `seed_topics` (list of strings), `competitor_refresh_hours` (int).

## Milestone 3 — Keyword Lab
| Method | Path | Notes |
|---|---|---|
| GET | /api/workspaces/{id}/keywords | candidates + latest relevance audit + vidIQ + ranking; status, kind, passed_only |
| POST | /api/workspaces/{id}/keywords/generate | from latest market brief (terms, breakout hashtags, tags, seeds, audience questions) |
| POST | /api/workspaces/{id}/keywords | manual add (`#tag` = hashtag) |
| PATCH | /api/workspaces/{id}/keywords/{kid} | status archived/candidate |
| POST | /api/workspaces/{id}/keywords/validate | candidate_ids? limit, threshold?, include_audited — ~101 quota units each |
| GET | /api/workspaces/{id}/keywords/{kid}/search-audits | full 10-result audits, newest first |
| POST | /api/workspaces/{id}/keywords/{kid}/vidiq-rescore | only after a YouTube pass |
| POST | /api/workspaces/{id}/vidiq/import | body {csv, geography?} — user's own vidIQ export |
| GET | /api/integrations/vidiq/status | |

Workspace setting: `keyword_relevance_threshold` (default 5).

## Milestone 4 — Channel Launch Studio
| Method | Path | Notes |
|---|---|---|
| POST | /api/workspaces/{id}/channel-plan/generate | body {force?}; same evidence returns the existing plan (`created=false`) |
| GET | /api/workspaces/{id}/channel-plan | latest plan with `effective` (user edits over generated), checklist |
| GET | /api/workspaces/{id}/channel-plans | version history |
| GET/PATCH | /api/workspaces/{id}/channel-plans/{pid} | PATCH {edits: chosen_name/positioning_statement/audience_promise/description/channel_keywords/exclusions_extra, status: draft/accepted/archived} |
| PATCH | /api/workspaces/{id}/launch-checklist/{item} | {done} — records who/when |
| GET | /api/workspaces/{id}/content-ideas | plan_id? (default latest), format, status, pillar |
| POST | /api/workspaces/{id}/content-ideas | manual idea {title, format, pillar?, keyword?, notes?} — always an experiment |
| PATCH | /api/workspaces/{id}/content-ideas/{iid} | {status: proposed/selected/rejected, notes?, title?, planned_for?, clear_planned?} |

## Milestone 5 — Content planner and production
| Method | Path | Notes |
|---|---|---|
| GET | /api/workspaces/{id}/planner | selected ideas with slot + project progress |
| POST | /api/workspaces/{id}/planner/schedule | {start?} — fills empty slots by plan cadence |
| GET | /api/workspaces/{id}/production-templates | |
| POST | /api/workspaces/{id}/production-templates/derive | from latest market brief |
| PATCH | /api/workspaces/{id}/production-templates/{tid} | name, is_default, structure, pacing |
| POST | /api/workspaces/{id}/content-ideas/{iid}/produce | creates (or returns) the project and runs eligible stages |
| GET | /api/workspaces/{id}/production · /production/{pid} | list (status?) · full project (stages, tasks, assets, QA, package) |
| POST | /api/workspaces/{id}/production/{pid}/advance · /cancel | |
| PATCH | /api/workspaces/{id}/production/{pid}/options | burn_captions, voice_provider (auto/manual/espeak), synthetic_disclosure |
| PUT | /api/workspaces/{id}/production/{pid}/script | {sections:[{key,text}], ready} — ready rejected while [VIẾT]/[WRITE] remain |
| POST/DELETE | /api/workspaces/{id}/production/{pid}/sources[/{index}] | {url, title?, note?}; YouTube URLs rejected |
| PATCH | /api/workspaces/{id}/production/{pid}/seo | {title?, description?, tags?} |
| POST | /api/workspaces/{id}/production/{pid}/confirm | {key: fact_check / rights} — human actor only |
| POST | /api/workspaces/{id}/production-tasks/{tid}/check · /skip | skip only for optional tasks (music) |
| POST | /api/workspaces/{id}/production/{pid}/inbox/scan | drop-folder import |
| POST | /api/workspaces/{id}/production/{pid}/assets | multipart: file, slot (voiceover/visuals/music/thumbnail), license?, ai_generated?, note? |
| POST | /api/workspaces/{id}/production/{pid}/visuals/local-cards | placeholder text cards for missing sections |
| PATCH | /api/workspaces/{id}/production-assets/{aid} | license, ai_generated, active, position |
| GET | /api/workspaces/{id}/production-assets/{aid}/file | serves the file (inside MEDIA_DIR only) |
| GET | /api/production/tools | ffmpeg / ffprobe / espeak availability |

Config: `MEDIA_DIR` (default `<data>/media`), `FFMPEG_PATH`, `FFPROBE_PATH`, `ESPEAK_PATH`, `VOICE_PROVIDER`, `INBOX_SCAN_SECONDS`.

## Settings and integrations (M5 addendum)
| Method | Path | Notes |
|---|---|---|
| GET | /api/settings/integrations | {store, items:[name,label,configured,source,hint(last 4)]} — never the value |
| PUT/DELETE | /api/settings/integrations/{name} | {value}; stored in the OS credential store |
| POST | /api/settings/integrations/{name}/test | read-only check (ElevenLabs subscription, Pexels search, YouTube i18nRegions 1 unit, Gemini models) |
| GET | /api/settings/elevenlabs/voices | voices + models |
| GET/PUT | /api/workspaces/{id}/voice | {voice_id, voice_name, model_id}; PUT regenerates voices of projects still in production |
| GET | /api/workspaces/{id}/production/{pid}/stock/search | provider nasa/pexels, q, kind image/video, page |
| POST | /api/workspaces/{id}/production/{pid}/stock/import | {provider, id, kind, section_key} |
