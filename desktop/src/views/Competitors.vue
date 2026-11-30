<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api } from "../api";
import { fmtTime } from "../format";
import WorkspacePicker from "../components/WorkspacePicker.vue";
import { CLASS_LABEL, FORMAT_LABEL, TEMPLATE_LABEL, dur, num, ratio, researchState, type Competitor, type VideoRow } from "../research";

interface Growth { status: string; gained?: number; per_day?: number; pct?: number | null; observed_hours?: number; observations?: number }
interface Detail {
  competitor: Competitor;
  channel: { title: string; url: string; description: string; created_at: string | null; age_days: number | null; is_new_channel: boolean | null; country_self_declared: string | null; keywords: string | null };
  snapshots: { captured_at: string; subscribers: number | null; total_views: number | null; video_count: number | null }[];
  growth: { subscribers: Record<string, Growth>; total_views: Record<string, Growth> };
  cadence: { uploads_last_90d: number; per_week: number; last_upload_days_ago: number | null };
  format_benchmarks: Record<string, { videos: number; median_views_per_day: number | null; outliers: number }>;
  videos: VideoRow[]; outlier_formula: string;
}

const tab = ref<"competitors" | "outliers">("competitors");
const comps = ref<Competitor[]>([]);
const outliers = ref<VideoRow[]>([]);
const fmt = ref<string>("");
const filter = ref<string>("");
const detail = ref<Detail | null>(null);
const addRef = ref("");
const err = ref("");
const busy = ref("");
const wsId = computed(() => researchState.workspaceId);

async function load() {
  if (!wsId.value) return;
  err.value = "";
  try {
    const q = fmt.value ? `&format=${fmt.value}` : "";
    const [c, o] = await Promise.all([
      api.get<Competitor[]>(`/api/workspaces/${wsId.value}/competitors`),
      api.get<{ items: VideoRow[] }>(`/api/workspaces/${wsId.value}/videos?outliers_only=true&limit=60${q}`),
    ]);
    comps.value = c; outliers.value = o.items;
  } catch (e) { err.value = (e as Error).message; }
}
watch([wsId, fmt], () => { detail.value = null; load(); }, { immediate: true });

async function act(label: string, fn: () => Promise<unknown>) {
  busy.value = label; err.value = "";
  try { await fn(); await load(); } catch (e) { err.value = (e as Error).message; } finally { busy.value = ""; }
}
const open = (c: Competitor) => act("open", async () => { detail.value = await api.get<Detail>(`/api/workspaces/${wsId.value}/competitors/${c.id}`); });
const setClass = (c: Competitor, v: string) => act("cls", () => api.patch(`/api/workspaces/${wsId.value}/competitors/${c.id}`, { classification: v }));
const setStatus = (c: Competitor, v: string) => act("st", () => api.patch(`/api/workspaces/${wsId.value}/competitors/${c.id}`, { status: v }));
const add = () => act("add", async () => { await api.post(`/api/workspaces/${wsId.value}/competitors`, { channel: addRef.value }); addRef.value = ""; });
const refresh = () => act("refresh", () => api.post(`/api/workspaces/${wsId.value}/competitors/refresh`));

const shown = computed(() => filter.value ? comps.value.filter((c) => c.classification === filter.value) : comps.value);
const counts = computed(() => comps.value.reduce((a, c) => ({ ...a, [c.classification]: (a[c.classification] ?? 0) + 1 }), {} as Record<string, number>));
const growthText = (g: Growth) => g.status === "ok" ? `+${num(g.gained)} (${num(g.per_day)}/ngày)` : "chưa đủ lịch sử";
const topVideos = computed(() => detail.value ? [...detail.value.videos].sort((a, b) => (b.ratio_vs_channel_median ?? 0) - (a.ratio_vs_channel_median ?? 0)).slice(0, 12) : []);
</script>

<template>
  <h1>Competitor Lab</h1>
  <p class="sub">Đối thủ được tìm tự động từ kết quả tìm kiếm YouTube theo chủ đề gốc, phân loại bằng quy tắc minh bạch. Bạn có thể sửa phân loại; hệ thống sẽ giữ lựa chọn của bạn.</p>
  <WorkspacePicker />
  <div v-if="err" class="error">{{ err }}</div>

  <div class="row bar">
    <div class="tabs">
      <button :class="{ on: tab === 'competitors' }" @click="tab = 'competitors'">Đối thủ ({{ comps.length }})</button>
      <button :class="{ on: tab === 'outliers' }" @click="tab = 'outliers'">Video vượt trội</button>
    </div>
    <div class="row">
      <input v-model="addRef" placeholder="Thêm kênh: @handle, UC… hoặc link" style="width:260px" @keyup.enter="add" />
      <button :disabled="!addRef || !!busy" @click="add">Thêm</button>
      <button :disabled="!!busy" @click="refresh">{{ busy === "refresh" ? "Đang cập nhật…" : "Cập nhật số liệu" }}</button>
    </div>
  </div>

  <template v-if="tab === 'competitors'">
    <div class="row filters">
      <button :class="{ on: !filter }" @click="filter = ''">Tất cả</button>
      <button v-for="(l, k) in CLASS_LABEL" :key="k" :class="{ on: filter === k }" @click="filter = k">{{ l }} <span class="muted">{{ counts[k] ?? 0 }}</span></button>
    </div>
    <div class="grid split" :class="{ withDetail: detail }">
      <div class="card tablecard">
        <table>
          <thead><tr><th>Kênh</th><th>Phân loại</th><th>Subscriber</th><th>Tuổi</th><th>Video đã thu</th><th>Liên quan</th><th></th></tr></thead>
          <tbody>
            <tr v-for="c in shown" :key="c.id" :class="{ sel: detail?.competitor.id === c.id }" @click="open(c)">
              <td><b>{{ c.channel.title }}</b><div class="muted small">{{ c.matched_queries.join(" · ") }}</div></td>
              <td @click.stop>
                <select :value="c.classification" @change="setClass(c, ($event.target as HTMLSelectElement).value)">
                  <option v-for="(l, k) in CLASS_LABEL" :key="k" :value="k">{{ l }}</option>
                </select>
                <div class="muted tiny">{{ c.classification_source === "user" ? "bạn chọn" : `quy tắc · khớp ${Math.round(Number(c.rationale.topic_match_ratio ?? 0) * 100)}%` }}</div>
              </td>
              <td>{{ c.channel.subscribers_hidden ? "ẩn" : num(c.channel.subscribers) }}</td>
              <td>{{ c.channel.age_days ?? "?" }}d <span v-if="c.channel.is_new_channel" class="pill ok">mới</span></td>
              <td>{{ c.channel.videos_collected }}</td>
              <td>{{ Math.round(c.relevance_score * 100) }}</td>
              <td @click.stop>
                <button v-if="c.status !== 'watching'" class="mini" @click="setStatus(c, 'watching')">Theo dõi</button>
                <span v-else class="pill ok">đang theo dõi</span>
                <button class="mini" title="Loại khỏi danh sách" @click="setStatus(c, 'dismissed')">✕</button>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="!shown.length" class="muted" style="padding:16px">Chưa có đối thủ. Vào Market Explorer → Tìm đối thủ.</p>
      </div>

      <div v-if="detail" class="card det">
        <div class="row" style="justify-content:space-between">
          <h2 style="margin:0"><a :href="detail.channel.url" target="_blank">{{ detail.channel.title }} ↗</a></h2>
          <button class="mini" @click="detail = null">Đóng</button>
        </div>
        <div class="muted small">Tạo kênh {{ fmtTime(detail.channel.created_at) }} ({{ detail.channel.age_days }} ngày) · quốc gia tự khai: {{ detail.channel.country_self_declared ?? "không có" }}</div>
        <div class="grid kp">
          <div><div class="muted tiny">Subscriber</div><b>{{ num(detail.competitor.channel.subscribers) }}</b></div>
          <div><div class="muted tiny">Tổng view</div><b>{{ num(detail.competitor.channel.total_views) }}</b></div>
          <div><div class="muted tiny">Đăng / tuần (90 ngày)</div><b>{{ detail.cadence.per_week }}</b></div>
          <div><div class="muted tiny">Lần đăng gần nhất</div><b>{{ detail.cadence.last_upload_days_ago ?? "?" }} ngày trước</b></div>
        </div>
        <div class="growth small">
          <b>Tăng trưởng</b> ({{ detail.snapshots.length }} lần chụp số liệu):
          view 24h {{ growthText(detail.growth.total_views["24h"]) }} · 7 ngày {{ growthText(detail.growth.total_views["7d"]) }} ·
          sub 24h {{ growthText(detail.growth.subscribers["24h"]) }}
          <div class="muted tiny">Cần ít nhất 2 lần chụp cách nhau đủ xa; hệ thống tự chụp lại theo lịch.</div>
        </div>
        <div class="muted small">Lý do phân loại: khớp chủ đề {{ Math.round(Number(detail.competitor.rationale.topic_match_ratio ?? 0) * 100) }}% trên {{ detail.competitor.rationale.videos_checked }} video · ngôn ngữ {{ detail.competitor.rationale.channel_language ?? "?" }} ({{ detail.competitor.rationale.language_source ?? "—" }})</div>
        <h2 style="margin-top:14px">Video nổi bật nhất của kênh</h2>
        <table class="vt">
          <tbody>
            <tr v-for="v in topVideos" :key="v.video_id">
              <td><a :href="v.url" target="_blank">{{ v.title }}</a><div class="muted tiny">{{ FORMAT_LABEL[v.format] }} · {{ dur(v.duration_seconds) }} · {{ v.age_days }} ngày</div></td>
              <td class="r">{{ num(v.views) }}<div class="muted tiny">{{ num(v.views_per_day) }}/ngày</div></td>
              <td class="r"><span :class="['pill', v.is_outlier ? 'warn' : '']">{{ ratio(v.ratio_vs_channel_median) }}</span></td>
            </tr>
          </tbody>
        </table>
        <div class="muted tiny" style="margin-top:6px">{{ detail.outlier_formula }}</div>
      </div>
    </div>
  </template>

  <template v-else>
    <div class="row filters">
      <button :class="{ on: !fmt }" @click="fmt = ''">Mọi định dạng</button>
      <button :class="{ on: fmt === 'long_form_candidate' }" @click="fmt = 'long_form_candidate'">Video dài</button>
      <button :class="{ on: fmt === 'short_candidate' }" @click="fmt = 'short_candidate'">Shorts</button>
    </div>
    <div class="card tablecard">
      <table>
        <thead><tr><th></th><th>Video</th><th>Kiểu tiêu đề</th><th>View</th><th>View/ngày</th><th>So với trung vị kênh</th><th>Like/view</th></tr></thead>
        <tbody>
          <tr v-for="v in outliers" :key="v.video_id">
            <td class="thumb"><img v-if="v.thumbnail_url" :src="v.thumbnail_url" alt="" loading="lazy" @error="($event.target as HTMLImageElement).style.display = 'none'" /></td>
            <td><a :href="v.url" target="_blank"><b>{{ v.title }}</b></a><div class="muted small">{{ v.channel_title }} · {{ FORMAT_LABEL[v.format] }} · {{ dur(v.duration_seconds) }} · {{ v.age_days }} ngày trước</div></td>
            <td class="small">{{ TEMPLATE_LABEL[v.title_template] }}</td>
            <td>{{ num(v.views) }}</td><td>{{ num(v.views_per_day) }}</td>
            <td><b>{{ ratio(v.ratio_vs_channel_median) }}</b><div class="muted tiny">so với {{ v.baseline_n }} video cùng định dạng</div></td>
            <td class="small">{{ v.approx_like_view_ratio != null ? (v.approx_like_view_ratio * 100).toFixed(1) + "%" : "ẩn" }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="!outliers.length" class="muted" style="padding:16px">Chưa có video vượt trội (cần ≥ 5 video cùng định dạng mỗi kênh để có mốc so sánh).</p>
    </div>
  </template>
</template>

<style scoped>
.bar { justify-content: space-between; margin-bottom: 12px; }
.tabs { display: flex; gap: 4px; }
.tabs button.on, .filters button.on { background: var(--text); color: var(--bg); border-color: var(--text); }
.filters { margin-bottom: 12px; gap: 6px; }
.filters button { padding: 4px 12px; border-radius: 99px; font-size: 13px; }
.split { grid-template-columns: 1fr; }
.split.withDetail { grid-template-columns: 1.15fr 1fr; align-items: start; }
.tablecard { padding: 0; overflow: auto; }
tbody tr { cursor: pointer; }
tbody tr:hover { background: var(--surface-2); }
tr.sel { background: var(--surface-2); }
select { width: auto; padding: 3px 6px; font-size: 12.5px; }
.small { font-size: 12.5px; } .tiny { font-size: 11.5px; }
.mini { padding: 2px 8px; font-size: 12px; }
.det { position: sticky; top: 16px; max-height: calc(100vh - 40px); overflow: auto; }
.kp { grid-template-columns: repeat(4, 1fr); margin: 12px 0; gap: 8px; }
.growth { background: var(--surface-2); border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; }
.vt td { padding: 6px 4px; font-size: 13px; }
.vt a { text-decoration: none; } .vt a:hover { text-decoration: underline; }
.r { text-align: right; white-space: nowrap; }
.thumb img { width: 96px; border-radius: 6px; display: block; }
a { text-decoration: none; }
</style>
