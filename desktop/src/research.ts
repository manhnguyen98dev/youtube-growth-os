// Types + helpers for Milestone 2 (market & competitor intelligence).
import { reactive } from "vue";

export interface Example { video_id: string; title: string; url: string; channel: string; views: number | null; views_per_day: number | null; ratio: number | null; format: string; published_at: string | null }
export interface FormatBlock { videos: number; median_views_per_day: number | null; p75_views_per_day: number | null; median_duration_seconds: number | null; outliers: number; channels: number }
export interface Opportunity { term: string; format: string; score: number; components: Record<string, number>; evidence: { videos: number; channels: number; outlier_videos: number; median_ratio: number | null; uploads_last_90d: number }; examples: Example[]; confidence: string }
export interface Pillar { term: string; videos: number; channels: number; median_ratio: number | null; outliers: number; format_mix: Record<string, number>; examples: Example[] }
export interface TermStat { term: string; videos: number; channels: number; outlier_videos: number; median_ratio: number | null; score: number }
export interface CompRow { competitor_id: number; channel: string; url: string; classification: string; age_days: number | null; is_new_channel: boolean | null; subscribers: number | null; uploads_per_week: number; relevance: number; median_views_per_day: number | null; topic_match_ratio: number | null }
export interface Template { template: string; videos: number; median_ratio: number | null; outliers: number; example: Example }
export interface Brief {
  id: number; workspace_id: number; generated_at: string; ai_status: string; region_code: string; language: string;
  corpus: { videos: number; channels: number; oldest_video: string | null; newest_video: string | null; is_mock: boolean };
  payload: {
    disclaimer: string;
    format_mix: { short_candidate: FormatBlock; long_form_candidate: FormatBlock; unknown: { videos: number }; share_pct: Record<string, number | null> };
    saturation: { recent_uploads_90d: number; channels_active_90d: number; hhi: number | null; concentration: string; leaders_by_views_per_day: { channel: string; share_pct: number }[]; new_channels_le_90d: number; median_uploads_per_week: number | null };
    topic_mix: { label: string; outliers: number; outliers_older_than_180d: number; outliers_last_60d: number };
    intent_mix: { search_led_candidates: { videos: number; median_ratio: number | null }; recommendation_led_candidates: { videos: number; median_ratio: number | null }; note: string };
    title_templates: Record<string, Template[]>;
    top_terms: TermStat[]; top_hashtags: TermStat[]; content_pillars: Pillar[];
    opportunities: { short_candidate: Opportunity[]; long_form_candidate: Opportunity[]; formula: string };
    outliers: { short_candidate: Example[]; long_form_candidate: Example[]; formula: string };
    competitor_shortlist: CompRow[]; competitors: CompRow[];
    comments: { fetched_videos: number; comments: number; disabled: number; questions_detected: number; retention: string };
    ai: { status: string; note: string };
  };
}
export interface Insight { id: number; insight_type: string; kind: string; statement: string; evidence: Record<string, unknown>[]; source: string; confidence: string; retrieved_at: string }
export interface Competitor {
  id: number; classification: string; classification_source: string; status: string; source: string; watchlist_id: number | null;
  relevance_score: number; search_hits: number; matched_queries: string[]; rationale: Record<string, unknown>;
  channel: { youtube_channel_id: string; title: string; url: string; thumbnail_url: string | null; created_at: string | null; age_days: number | null; is_new_channel: boolean | null; is_mock: boolean; subscribers: number | null; subscribers_hidden: boolean; total_views: number | null; video_count: number | null; videos_collected: number; snapshot_at: string | null };
}
export interface VideoRow {
  video_id: string; url: string; title: string; channel_title: string; competitor_id: number; published_at: string | null; age_days: number | null;
  duration_seconds: number | null; format: string; format_confidence: string; format_reason: string; title_template: string; hashtags: string[];
  tags_available: boolean; views: number | null; likes: number | null; comments: number | null; approx_like_view_ratio: number | null;
  views_per_day: number | null; ratio_vs_channel_median: number | null; baseline_n: number; confidence: string; views_per_subscriber: number | null;
  is_outlier: boolean; thumbnail_url: string | null; is_mock: boolean;
}
export interface Run { id: number; run_type: string; status: string; trigger: string; quota_units_used: number; stats: Record<string, number>; error: string | null; is_mock: boolean; started_at: string; finished_at: string | null; queries?: { query: string; region_code: string; relevance_language: string; results: number; channels: number; quota_cost: number }[] }
export interface Quota { quota_day_pacific: string; units_used: number; units_budget: number; provider_limit_units: number; reserve_units: number; search_calls: number; search_budget: number; provider_quota_exhausted: boolean; workspaces: { workspace_id: number; name: string; units: number; search_calls: number; budget_units: number }[] }

export const CLASS_LABEL: Record<string, string> = { direct: "Trực tiếp", adjacent: "Lân cận", format_reference: "Tham khảo định dạng", out_of_market: "Ngoài thị trường" };
export const FORMAT_LABEL: Record<string, string> = { short_candidate: "Shorts (ứng viên)", long_form_candidate: "Video dài (ứng viên)", unknown: "Chưa rõ" };
export const TEMPLATE_LABEL: Record<string, string> = { comparison: "So sánh", how_to: "Hướng dẫn", how_it_works: "Giải thích / tại sao", list: "Danh sách / Top", question: "Câu hỏi", case_study: "Câu chuyện / case study", curiosity_gap: "Gây tò mò", promise: "Lời hứa", statement: "Khẳng định" };
export const CONC_LABEL: Record<string, string> = { concentrated: "Tập trung (vài kênh chiếm phần lớn)", moderately_concentrated: "Tập trung vừa", fragmented: "Phân tán", unknown: "Chưa rõ" };
export const MIX_LABEL: Record<string, string> = { evergreen_leaning: "Thiên về evergreen", trend_leaning: "Thiên về xu hướng", mixed: "Hỗn hợp", insufficient_data: "Chưa đủ dữ liệu" };
export const COMPONENT_LABEL: Record<string, string> = { performance_lift: "Hiệu suất vượt trội", breadth_channels: "Nhiều kênh cùng thắng", repeat_outliers: "Outlier lặp lại", low_recent_supply: "Ít cạnh tranh gần đây" };

export const num = (n: number | null | undefined, d = 0) => n == null ? "—" : new Intl.NumberFormat("vi-VN", { maximumFractionDigits: d, notation: n >= 1e6 ? "compact" : "standard" }).format(n);
export const ratio = (r: number | null | undefined) => r == null ? "—" : `${r.toFixed(r >= 10 ? 0 : 1)}×`;
export function dur(s: number | null | undefined): string {
  if (s == null) return "—";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}` : `${m}:${String(x).padStart(2, "0")}`;
}

// Workspace picked on the research screens (shared between Market Explorer and Competitor Lab).
export const researchState = reactive({ workspaceId: 0 });
