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
