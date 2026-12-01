// Thin typed client for the local FastAPI backend (127.0.0.1 only).
const BASE = import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8765";
let TOKEN = import.meta.env.VITE_LOCAL_API_TOKEN ?? "dev-local-token-change-me";
export let IS_DESKTOP = false;

/** In the installed app the Tauri shell starts the backend with a fresh random token; fetch it and wait
 *  until the backend answers (first start migrates the database, which can take a few seconds). */
export async function initApi(): Promise<void> {
  if (!("__TAURI_INTERNALS__" in window)) return;
  const { invoke } = await import("@tauri-apps/api/core");
  const cfg = await invoke<{ base: string; token: string; desktop: boolean }>("api_config");
  TOKEN = cfg.token;
  IS_DESKTOP = cfg.desktop;
  for (let i = 0; i < 60; i++) {
    try {
      if ((await fetch(BASE + "/health")).ok) return;
    } catch { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 500));
  }
}
export const OPERATOR = import.meta.env.VITE_OPERATOR_NAME ?? "local-desktop-user";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: unknown) {
    super(message);
  }
}

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { "X-Actor": OPERATOR };
  if (method !== "GET") headers["X-Local-Token"] = TOKEN;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(BASE + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError(0, "backend_unreachable", `Không kết nối được backend tại ${BASE}. Backend đã chạy chưa?`);
  }
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = data.error ?? {};
    throw new ApiError(res.status, e.code ?? "error", e.message ?? res.statusText, e.details);
  }
  return data as T;
}

export const API_BASE = BASE;

async function upload<T>(path: string, form: FormData): Promise<T> {
  let res: Response;
  try {
    res = await fetch(BASE + path, { method: "POST", headers: { "X-Actor": OPERATOR, "X-Local-Token": TOKEN }, body: form });
  } catch {
    throw new ApiError(0, "backend_unreachable", `Không kết nối được backend tại ${BASE}. Backend đã chạy chưa?`);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = data.error ?? {};
    throw new ApiError(res.status, e.code ?? "error", e.message ?? res.statusText, e.details);
  }
  return data as T;
}

export const api = {
  upload,
  get: <T>(p: string) => req<T>("GET", p),
  post: <T>(p: string, b?: unknown) => req<T>("POST", p, b ?? {}),
  put: <T>(p: string, b: unknown) => req<T>("PUT", p, b),
  patch: <T>(p: string, b: unknown) => req<T>("PATCH", p, b),
  del: <T>(p: string) => req<T>("DELETE", p),
};

export interface ChannelAuth { id: number; youtube_channel_id: string; channel_title: string; status: string; is_mock: boolean; scopes: string[]; verified_at: string | null }
export interface Workspace {
  id: number; slug: string; name: string; description: string | null; market_country: string; language: string;
  timezone: string; priority: number; status: string; content_strategy: string; daily_youtube_quota_units: number;
  monthly_ai_budget_vnd: number; created_at: string; authorization: ChannelAuth | null;
}
export interface Version {
  id: number; version_number: number; title: string; description: string; tags: string[]; category_id: string | null;
  playlist_id: string | null; language: string | null; visibility: string; scheduled_publish_at: string | null;
  video_asset_ref: string | null; thumbnail_asset_ref: string | null; target_channel_id: string;
  synthetic_media_disclosure: boolean; qa_warnings: string[]; evidence_links: string[]; content_hash: string;
  created_by: string; created_at: string;
}
export interface Package { id: number; workspace_id: number; working_title: string; content_format: string; state: string; current_version: Version | null; created_at: string; updated_at: string }
export interface Approval {
  id: number; workspace_id: number; package_id: number; version_id: number; content_hash: string; target_channel_id: string;
  status: string; requested_at: string; decided_at: string | null; decided_by: string | null; decision_note: string | null;
  workspace_name: string; channel_title: string | null; channel_is_mock: boolean; package_state: string; working_title: string;
  version: Version; is_current_version: boolean;
}
export interface EventRow { id: number; package_id: number; event_type: string; from_state: string | null; to_state: string | null; actor: string; note: string | null; payload: Record<string, unknown>; created_at: string }
export interface MockAccount { subject: string; label: string; is_mock: boolean; channels: { channel_id: string; title: string }[]; error?: string | null }
export interface PubJob { id: number; package_id: number; version_id: number; action: string; youtube_video_id: string | null; readback_privacy_status: string | null; status: string; is_mock: boolean; error: string | null; created_at: string }
export interface DeviceFlow { flow_id: string; user_code: string; verification_url: string; expires_in: number; status: string; error: string | null; email: string | null }
