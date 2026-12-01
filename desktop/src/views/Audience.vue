<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api } from "../api";
import WorkspacePicker from "../components/WorkspacePicker.vue";
import { researchState } from "../research";

interface Sample { excerpt: string; comment_id: string; video_id: string; video_title: string; likes: number; url: string }
interface Cluster { id: number; source: string; category: string; category_label: string; theme: string; label: string; comments: number; videos: number; likes: number; score: number; status: string; idea_id: number | null; samples: Sample[] }
interface Run { id: number; scope: string; status: string; videos: number; comments: number; disabled: number; quota_units: number; is_mock: boolean; error: string | null; finished_at: string | null }
interface Insights { categories: Record<string, Cluster[]>; category_labels: Record<string, string>; totals: Record<string, number>; comments_stored: number; last_run: Run | null; privacy: string; retention_days: number }
interface Draft { id: number; text: string; kind: string; status: string; decided_by: string | null; has_placeholders: boolean; comment: { excerpt: string; category: string; theme: string; likes: number; video_title: string; url: string } }

const wsId = computed(() => researchState.workspaceId);
const tab = ref<"competitor" | "own" | "replies">("competitor");
const data = ref<Insights | null>(null);
const drafts = ref<Draft[]>([]);
const edit = ref<Record<number, string>>({});
const err = ref(""); const info = ref(""); const busy = ref("");
const ORDER = ["request", "question", "confusion", "objection", "praise"];
const TONE: Record<string, string> = { request: "ok", question: "", confusion: "warn", objection: "bad", praise: "ok" };

async function load() {
  if (!wsId.value) return;
  err.value = "";
  try {
    if (tab.value === "replies") drafts.value = await api.get<Draft[]>(`/api/workspaces/${wsId.value}/audience/reply-drafts`);
    else data.value = await api.get<Insights>(`/api/workspaces/${wsId.value}/audience/insights?source=${tab.value}`);
  } catch (e) { err.value = (e as Error).message; }
}
watch([wsId, tab], load, { immediate: true });

async function act(label: string, fn: () => Promise<unknown>) {
  busy.value = label; err.value = ""; info.value = "";
  try { await fn(); await load(); } catch (e) { err.value = (e as Error).message; } finally { busy.value = ""; }
}
const collect = () => act("collect", async () => {
  const r = await api.post<{ run: Run }>(`/api/workspaces/${wsId.value}/audience/collect`, { scope: tab.value === "own" ? "own" : "competitors", videos: 8 });
  info.value = `Đã đọc ${r.run.comments} bình luận từ ${r.run.videos} video (${r.run.quota_units} quota)${r.run.disabled ? `, ${r.run.disabled} video tắt bình luận` : ""}.`;
});
const toIdea = (c: Cluster) => act(`i${c.id}`, async () => { await api.post(`/api/workspaces/${wsId.value}/audience/clusters/${c.id}/idea`, {}); info.value = "Đã thêm vào danh sách ý tưởng (Channel Launch Studio → 30 ý tưởng)."; });
const dismiss = (c: Cluster) => act(`d${c.id}`, () => api.patch(`/api/workspaces/${wsId.value}/audience/clusters/${c.id}`, { status: "dismissed" }));
const makeDrafts = () => act("drafts", async () => { const r = await api.post<{ created: number }>(`/api/workspaces/${wsId.value}/audience/reply-drafts`); info.value = r.created ? `Đã soạn ${r.created} câu trả lời nháp.` : "Không có bình luận mới cần trả lời. Hãy đọc bình luận kênh của bạn trước."; });
const saveDraft = (d: Draft) => act(`s${d.id}`, () => api.patch(`/api/workspaces/${wsId.value}/audience/reply-drafts/${d.id}`, { text: edit.value[d.id] ?? d.text }));
const setDraft = (d: Draft, status: string) => act(`a${d.id}`, () => api.patch(`/api/workspaces/${wsId.value}/audience/reply-drafts/${d.id}`, { status }));
const copyOpen = async (d: Draft) => { await navigator.clipboard?.writeText(d.text).catch(() => undefined); window.open(d.comment.url, "_blank"); info.value = "Đã chép câu trả lời. Dán vào ô trả lời trên YouTube, rồi bấm “Đã trả lời”."; };
const DS: Record<string, [string, string]> = { draft: ["Nháp", ""], approved: ["Đã duyệt", "ok"], done: ["Đã trả lời", "ok"], dismissed: ["Bỏ qua", ""] };
</script>

<template>
  <h1>Audience Insights</h1>
  <p class="sub">Người xem hỏi gì, chưa hiểu gì, muốn xem gì: gom từ bình luận công khai thành chủ đề, có dẫn chứng nguyên văn, rồi biến thành ý tưởng video.</p>
  <WorkspacePicker />
  <div v-if="err" class="error">{{ err }}</div>
  <div v-if="info" class="info">{{ info }}</div>

  <div class="tabs">
    <button :class="{ on: tab === 'competitor' }" @click="tab = 'competitor'">Bình luận ở kênh đối thủ</button>
    <button :class="{ on: tab === 'own' }" @click="tab = 'own'">Bình luận ở kênh của bạn</button>
    <button :class="{ on: tab === 'replies' }" @click="tab = 'replies'">Trợ lý trả lời (nháp)</button>
  </div>

  <template v-if="tab !== 'replies' && data">
    <div class="card row bar">
      <div class="small muted">
        <template v-if="data.last_run">Lần đọc gần nhất: {{ data.last_run.comments }} bình luận / {{ data.last_run.videos }} video · {{ data.last_run.quota_units }} quota<span v-if="data.last_run.is_mock" class="pill mock">MOCK</span></template>
        <template v-else>Chưa đọc bình luận lần nào.</template>
      </div>
      <button class="primary" :disabled="!!busy" @click="collect">{{ busy === 'collect' ? "Đang đọc…" : tab === 'own' ? "Đọc bình luận kênh của bạn" : "Đọc bình luận video nổi bật của đối thủ" }}</button>
    </div>
    <div class="tot">
      <div v-for="k in ORDER" :key="k" class="t"><b>{{ data.totals[k] }}</b><span>{{ data.category_labels[k] }}</span></div>
    </div>
    <template v-for="k in ORDER" :key="k">
      <div v-if="data.categories[k]?.length" class="card grp">
        <h2>{{ data.category_labels[k] }}</h2>
        <div v-for="c in data.categories[k]" :key="c.id" class="cl">
          <div class="hd">
            <div><b>{{ c.label }}</b>
              <div class="tiny muted">{{ c.comments }} bình luận · {{ c.videos }} video · {{ c.likes }} like · mô tả do app tóm tắt</div></div>
            <div class="row act">
              <span v-if="c.idea_id" class="pill ok">đã thành ý tưởng</span>
              <button v-else-if="k !== 'praise'" class="primary" :disabled="!!busy" @click="toIdea(c)">Thành ý tưởng video</button>
              <button :disabled="!!busy" @click="dismiss(c)">Bỏ qua</button>
            </div>
          </div>
          <div v-for="s in c.samples.slice(0, 3)" :key="s.comment_id" class="q">
            <span class="pill" :class="TONE[k]">nguyên văn</span> “{{ s.excerpt }}”
            <a :href="s.url" target="_blank" class="tiny">{{ s.likes }} like · xem bình luận</a>
          </div>
        </div>
      </div>
    </template>
    <p class="tiny muted">🔒 {{ data.privacy }}</p>
  </template>

  <template v-if="tab === 'replies'">
    <div class="card row bar">
      <div class="small muted">App chỉ soạn nháp. Bạn sửa chỗ [ … ], duyệt, rồi tự dán trả lời trên YouTube. App không bao giờ tự đăng bình luận.</div>
      <button class="primary" :disabled="!!busy" @click="makeDrafts">Soạn nháp cho bình luận mới</button>
    </div>
    <div v-if="!drafts.length" class="card muted">Chưa có nháp. Vào tab “Bình luận ở kênh của bạn”, bấm đọc bình luận, rồi quay lại đây.</div>
    <div v-for="d in drafts" :key="d.id" class="card dr" :class="{ dim: d.status === 'dismissed' || d.status === 'done' }">
      <div class="q"><span class="pill">nguyên văn</span> “{{ d.comment.excerpt }}” <span class="tiny muted">· {{ d.comment.video_title }} · {{ d.comment.likes }} like</span></div>
      <textarea rows="3" :value="edit[d.id] ?? d.text" @input="edit[d.id] = ($event.target as HTMLTextAreaElement).value" :disabled="d.status === 'done'"></textarea>
      <div class="row">
        <span class="pill" :class="DS[d.status][1]">{{ DS[d.status][0] }}</span>
        <span v-if="d.has_placeholders && d.status === 'draft'" class="tiny warn">Còn chỗ [ … ] cần điền</span>
        <span class="grow"></span>
        <template v-if="d.status === 'draft'">
          <button :disabled="!!busy || edit[d.id] === undefined" @click="saveDraft(d)">Lưu</button>
          <button class="primary" :disabled="!!busy || d.has_placeholders" @click="setDraft(d, 'approved')">Duyệt</button>
          <button :disabled="!!busy" @click="setDraft(d, 'dismissed')">Bỏ qua</button>
        </template>
        <template v-if="d.status === 'approved'">
          <button class="primary" @click="copyOpen(d)">Chép và mở bình luận</button>
          <button :disabled="!!busy" @click="setDraft(d, 'done')">Đã trả lời</button>
        </template>
      </div>
    </div>
  </template>
</template>

<style scoped>
.info { background: var(--ok-soft); color: var(--ok); padding: 10px 14px; border-radius: 8px; margin-bottom: 12px; }
.small { font-size: 12.5px; } .tiny { font-size: 11.5px; } .warn { color: var(--warn); }
.tabs { display: flex; gap: 6px; margin: 4px 0 14px; }
.tabs button.on { background: var(--text); color: var(--bg); }
.bar { justify-content: space-between; margin-bottom: 12px; }
.tot { display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; margin-bottom: 12px; }
.t { background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; display: flex; flex-direction: column; }
.t b { font-size: 22px; } .t span { font-size: 12px; color: var(--muted); }
.grp { margin-bottom: 12px; }
.cl { padding: 10px 0; border-top: 1px dashed var(--line); }
.cl:first-of-type { border-top: 0; }
.hd { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; margin-bottom: 6px; }
.act { flex: none; }
.q { font-size: 13px; margin: 4px 0; }
.q a { margin-left: 6px; }
.dr { margin-bottom: 10px; display: flex; flex-direction: column; gap: 8px; }
.dr.dim { opacity: .6; }
.grow { flex: 1; }
</style>
