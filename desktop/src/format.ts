export const STATE_LABEL: Record<string, string> = {
  draft: "Nháp", research_ready: "Đã nghiên cứu", production_in_progress: "Đang sản xuất", qa_failed: "QA lỗi",
  qa_passed: "QA đạt", awaiting_approval: "Chờ duyệt", approved: "Đã duyệt", uploading_private: "Đang tải lên (riêng tư)",
  uploaded_private: "Đã tải lên (riêng tư)", scheduled: "Đã lên lịch", published: "Đã đăng", verified: "Đã xác minh",
  rejected: "Từ chối", changes_requested: "Yêu cầu sửa", upload_failed: "Tải lên lỗi", approval_expired: "Duyệt hết hiệu lực",
  cancelled: "Đã huỷ",
};
export const STATE_TONE: Record<string, string> = {
  awaiting_approval: "warn", approved: "ok", verified: "ok", published: "ok", scheduled: "ok", uploaded_private: "ok",
  qa_failed: "bad", rejected: "bad", upload_failed: "bad", approval_expired: "bad", changes_requested: "warn",
};
export const VIS_LABEL: Record<string, string> = { private: "Riêng tư", unlisted: "Không công khai", public: "Công khai" };

export function fmtTime(iso: string | null, tz?: string): string {
  if (!iso) return "—";
  return new Intl.DateTimeFormat("vi-VN", { dateStyle: "medium", timeStyle: "short", timeZone: tz }).format(new Date(iso));
}
export const shortHash = (h: string) => `${h.slice(0, 8)}…${h.slice(-4)}`;
export const vnd = (n: number) => new Intl.NumberFormat("vi-VN").format(n) + " ₫";

/** URL-safe slug from a Vietnamese/any name: strips accents, đ → d, a-z0-9 and dashes. */
export function slugify(s: string): string {
  const base = s.normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[đĐ]/g, "d").toLowerCase()
    .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60);
  return base.length >= 2 ? base : `kenh-${base || "moi"}`;
}
