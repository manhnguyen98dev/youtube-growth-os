<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api } from "../api";
import WorkspacePicker from "../components/WorkspacePicker.vue";
import { researchState } from "../research";

interface Row { video_id: string; title: string; published_at: string | null; format: string; views: number | null; views_per_day: number | null; ratio_vs_channel_median: number | null; ctr_percent: number | null; avg_percentage_viewed: number | null; pillar?: string | null; made_with_app: boolean; is_mock: boolean }
interface Learning { dimension: string; value: string; videos: number; median_ratio: number | null; median_ctr: number | null; confidence: string; statement: string }
interface Out { channel: { id: string; title: string; is_mock: boolean } | null; videos: Row[]; learnings: Learning[]; min_videos_note: string; metrics_note: string }

const wsId = computed(() => researchState.workspaceId);
const data = ref<Out | null>(null);
const err = ref(""); const info = ref(""); const busy = ref("");
const period = ref("28 ngày gần nhất");
const fileEl = ref<HTMLInputElement | null>(null);

async function load() {
  if (!wsId.value) return;
  try { data.value = await api.get<Out>(`/api/workspaces/${wsId.value}/learning`); } catch (e) { err.value = (e as Error).message; }
}
watch(wsId, load, { immediate: true });
async function act(label: string, fn: () => Promise<unknown>) {
  busy.value = label; err.value = ""; info.value = "";
  try { await fn(); } catch (e) { err.value = (e as Error).message; } finally { busy.value = ""; }
}
const refresh = () => act("r", async () => {
  const r = await api.post<Out & { refresh: { videos: number; quota_units: number; note?: string | null } }>(`/api/workspaces/${wsId.value}/learning/refresh`);
  data.value = r; info.value = r.refresh.note ?? `Đã cập nhật ${r.refresh.videos} video (${r.refresh.quota_units} quota).`;
});
const importCsv = () => act("c", async () => {
  const f = fileEl.value?.files?.[0]; if (!f) return;
  const fd = new FormData(); fd.append("file", f); fd.append("period", period.value);
  const r = await api.upload<Out & { import: { imported: number; skipped_rows: number } }>(`/api/workspaces/${wsId.value}/learning/studio-csv`, fd);
  data.value = r; info.value = `Đã nhập số liệu Studio cho ${r.import.imported} video.`;
});
const DIM: Record<string, string> = { format: "Định dạng", pillar: "Trụ cột nội dung", title_template: "Kiểu tiêu đề", template: "Mẫu sản xuất" };
const CONF: Record<string, [string, string]> = { low: ["tin cậy thấp", ""], medium: ["tin cậy vừa", "warn"], high: ["tin cậy cao", "ok"] };
const n = (x: number | null | undefined) => (x == null ? "—" : x.toLocaleString("vi-VN"));
</script>

<template>
  <h1>Analytics & Learning</h1>
  <p class="sub">Số liệu thật của kênh bạn. App so sánh video nào hiệu quả hơn mức chung của kênh, và dùng kết luận đủ tin cậy để xếp lịch ý tưởng và chọn mẫu sản xuất.</p>
  <WorkspacePicker />
  <div v-if="err" class="error">{{ err }}</div>
  <div v-if="info" class="info">{{ info }}</div>
  <template v-if="data">
    <div class="card row bar">
      <div><b>{{ data.channel?.title ?? "Chưa kết nối kênh" }}</b> <span v-if="data.channel?.is_mock" class="pill mock">MOCK</span>
        <div class="tiny muted">{{ data.metrics_note }}</div></div>
      <button class="primary" :disabled="!!busy || !data.channel" @click="refresh">{{ busy === 'r' ? "Đang cập nhật…" : "Cập nhật số liệu kênh" }}</button>
    </div>
    <div class="card row bar">
      <span class="small">Nhập CSV từ YouTube Studio</span>
      <input ref="fileEl" type="file" accept=".csv" style="width:auto" />
      <input v-model="period" style="width:180px" placeholder="Khoảng thời gian" />
      <button :disabled="!!busy" @click="importCsv">{{ busy === 'c' ? "Đang nhập…" : "Nhập" }}</button>
    </div>

    <div class="card" style="margin-bottom:12px">
      <h2>Kết luận từ kênh của bạn</h2>
      <p v-if="!data.learnings.length" class="muted small">Chưa đủ dữ liệu. {{ data.min_videos_note }}</p>
      <div v-for="l in data.learnings" :key="l.dimension + l.value" class="ln">
        <span class="tag">{{ DIM[l.dimension] ?? l.dimension }}</span>
        <span class="ratio" :class="(l.median_ratio ?? 1) >= 1.2 ? 'up' : (l.median_ratio ?? 1) <= 0.8 ? 'down' : ''">{{ l.median_ratio }}x</span>
        <span class="grow">{{ l.statement }}</span>
        <span class="pill" :class="CONF[l.confidence][1]">{{ CONF[l.confidence][0] }}</span>
      </div>
      <p v-if="data.learnings.length" class="tiny muted">{{ data.min_videos_note }}</p>
    </div>

    <div class="card">
      <h2>Video trên kênh</h2>
      <table v-if="data.videos.length">
        <thead><tr><th>Video</th><th>Lượt xem</th><th>Xem/ngày</th><th>So với kênh</th><th>CTR</th><th>% xem</th></tr></thead>
        <tbody>
          <tr v-for="v in data.videos" :key="v.video_id">
            <td><a :href="`https://www.youtube.com/watch?v=${v.video_id}`" target="_blank">{{ v.title }}</a>
              <div class="tiny muted">{{ v.format === 'short_candidate' ? 'Shorts' : 'Video dài' }}<template v-if="v.pillar"> · {{ v.pillar }}</template><template v-if="v.made_with_app"> · làm bằng app</template></div></td>
            <td>{{ n(v.views) }}</td><td>{{ v.views_per_day ?? "—" }}</td>
            <td><span class="ratio" :class="(v.ratio_vs_channel_median ?? 1) >= 1.2 ? 'up' : (v.ratio_vs_channel_median ?? 1) <= 0.8 ? 'down' : ''">{{ v.ratio_vs_channel_median ?? "—" }}x</span></td>
            <td>{{ v.ctr_percent != null ? v.ctr_percent + "%" : "—" }}</td><td>{{ v.avg_percentage_viewed != null ? v.avg_percentage_viewed + "%" : "—" }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="muted small">Bấm “Cập nhật số liệu kênh” để lấy danh sách video công khai của kênh.</p>
    </div>
  </template>
</template>

<style scoped>
.info { background: var(--ok-soft); color: var(--ok); padding: 10px 14px; border-radius: 8px; margin-bottom: 12px; }
.small { font-size: 12.5px; } .tiny { font-size: 11.5px; }
.bar { justify-content: space-between; margin-bottom: 12px; gap: 12px; }
.ln { display: flex; gap: 10px; align-items: center; padding: 8px 0; border-top: 1px dashed var(--line); font-size: 13.5px; }
.ln:first-of-type { border-top: 0; }
.tag { font-size: 11.5px; color: var(--muted); width: 120px; flex: none; }
.ratio { font-weight: 700; font-variant-numeric: tabular-nums; }
.ratio.up { color: var(--ok); } .ratio.down { color: var(--bad); }
.grow { flex: 1; }
</style>
