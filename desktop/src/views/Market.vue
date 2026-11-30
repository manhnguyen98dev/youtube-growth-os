<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api } from "../api";
import { fmtTime } from "../format";
import WorkspacePicker from "../components/WorkspacePicker.vue";
import {
  CLASS_LABEL, COMPONENT_LABEL, CONC_LABEL, FORMAT_LABEL, MIX_LABEL, TEMPLATE_LABEL, dur, num, ratio, researchState,
  type Brief, type Insight, type Quota, type Run,
} from "../research";

const brief = ref<Brief | null>(null);
const insights = ref<Insight[]>([]);
const quota = ref<Quota | null>(null);
const seeds = ref("");
const err = ref("");
const busy = ref("");
const lastRun = ref<Run | null>(null);
const oppTab = ref<"long_form_candidate" | "short_candidate">("long_form_candidate");
const source = ref("");

const wsId = computed(() => researchState.workspaceId);

async function load() {
  if (!wsId.value) return;
  err.value = "";
  try {
    const [b, ins, st, settings] = await Promise.all([
      api.get<Brief | null>(`/api/workspaces/${wsId.value}/market/briefs/latest`),
      api.get<Insight[]>(`/api/workspaces/${wsId.value}/audience-insights`),
      api.get<{ data_source: string; quota: Quota }>("/api/research/status"),
      api.get<Record<string, unknown>>(`/api/workspaces/${wsId.value}/settings`),
    ]);
    brief.value = b; insights.value = ins; quota.value = st.quota; source.value = st.data_source;
    seeds.value = ((settings.seed_topics as string[]) ?? []).join(", ");
    if (b && !b.payload.opportunities.long_form_candidate.length) oppTab.value = "short_candidate";
  } catch (e) { err.value = (e as Error).message; }
}
watch(wsId, load, { immediate: true });

async function act(label: string, fn: () => Promise<unknown>) {
  busy.value = label; err.value = "";
  try { await fn(); await load(); } catch (e) { err.value = (e as Error).message; } finally { busy.value = ""; }
}
const saveSeeds = () => api.put(`/api/workspaces/${wsId.value}/settings`, { seed_topics: seeds.value.split(",").map((s) => s.trim()).filter(Boolean) });
const discover = () => act("discover", async () => { await saveSeeds(); lastRun.value = await api.post<Run>(`/api/workspaces/${wsId.value}/competitors/discover`, { max_queries: 3, channels_per_run: 12 }); });
const analyze = () => act("analyze", async () => { await api.post(`/api/workspaces/${wsId.value}/market/analyze`, { include_comments: true, comment_videos: 5 }); });

const p = computed(() => brief.value?.payload);
const questions = computed(() => insights.value.filter((i) => i.insight_type === "audience_question"));
const computedIns = computed(() => insights.value.filter((i) => i.kind === "computed"));
const opps = computed(() => p.value?.opportunities[oppTab.value] ?? []);
const quotaPct = computed(() => quota.value ? Math.min(100, quota.value.units_used / quota.value.units_budget * 100) : 0);
const wsQuota = computed(() => quota.value?.workspaces.find((w) => w.workspace_id === wsId.value));
</script>

<template>
  <div class="row head">
    <div>
      <h1>Market Explorer</h1>
      <p class="sub">Nghiên cứu thị trường từ dữ liệu công khai của YouTube. Mọi con số đều có nguồn và có thể mở video gốc.</p>
    </div>
    <span class="pill" :class="source === 'mock' ? 'mock' : 'ok'">{{ source === "mock" ? "DỮ LIỆU MOCK" : "YouTube Data API v3 · dữ liệu thật" }}</span>
  </div>
  <WorkspacePicker />
  <div v-if="err" class="error">{{ err }}</div>

  <div class="grid controls">
    <div class="card">
      <h2>Chủ đề gốc (seed topics)</h2>
      <input v-model="seeds" placeholder="vd: khoa học vũ trụ, lỗ đen, giải thích khoa học" />
      <div class="row" style="margin-top:10px">
        <button class="primary" :disabled="!!busy" @click="discover">{{ busy === "discover" ? "Đang tìm đối thủ…" : "1 · Tìm đối thủ" }}</button>
        <button :disabled="!!busy" @click="analyze">{{ busy === "analyze" ? "Đang phân tích…" : "2 · Phân tích thị trường" }}</button>
      </div>
      <div v-if="lastRun" class="muted small" style="margin-top:8px">
        Lần chạy #{{ lastRun.id }}: {{ lastRun.status }} · {{ lastRun.stats.channels_found }} kênh xuất hiện, {{ lastRun.stats.competitors_created }} đối thủ mới · tốn {{ lastRun.quota_units_used }} quota
        <span v-if="lastRun.error" class="warnText"> · {{ lastRun.error }}</span>
      </div>
    </div>
    <div v-if="quota" class="card">
      <h2>Quota YouTube hôm nay</h2>
      <div class="bar"><i :style="{ width: quotaPct + '%' }"></i></div>
      <div class="row small muted" style="justify-content:space-between; margin-top:6px">
        <span>{{ num(quota.units_used) }} / {{ num(quota.units_budget) }} đơn vị</span>
        <span>search: {{ quota.search_calls }}/{{ quota.search_budget }}</span>
      </div>
      <div v-if="wsQuota" class="small muted">Kênh này: {{ num(wsQuota.units) }} / {{ num(wsQuota.budget_units) }} đơn vị</div>
      <div class="small muted">Ngày quota theo giờ Pacific ({{ quota.quota_day_pacific }}), dự phòng {{ num(quota.reserve_units) }} đơn vị.</div>
    </div>
  </div>

  <div v-if="!brief" class="card empty">Chưa có báo cáo thị trường cho kênh này. Nhập chủ đề gốc, bấm <b>Tìm đối thủ</b> rồi <b>Phân tích thị trường</b>.</div>

  <template v-if="brief && p">
    <div class="meta muted small">
      Báo cáo #{{ brief.id }} · {{ fmtTime(brief.generated_at) }} · {{ brief.corpus.videos }} video từ {{ brief.corpus.channels }} kênh đối thủ ·
      thị trường {{ brief.region_code }} / {{ brief.language }} <span v-if="brief.corpus.is_mock" class="pill mock">MOCK</span>
    </div>

    <div class="grid four">
      <div class="card kpi" v-for="f in (['long_form_candidate', 'short_candidate'] as const)" :key="f">
        <div class="muted small">{{ FORMAT_LABEL[f] }} · {{ p.format_mix.share_pct[f] ?? 0 }}% số video</div>
        <div class="stat">{{ num(p.format_mix[f].median_views_per_day) }}<span class="unit"> view/ngày (trung vị)</span></div>
        <div class="small muted">p75 {{ num(p.format_mix[f].p75_views_per_day) }} · dài {{ dur(p.format_mix[f].median_duration_seconds) }} · {{ p.format_mix[f].outliers }} outlier · {{ p.format_mix[f].channels }} kênh</div>
      </div>
      <div class="card kpi">
        <div class="muted small">Mức độ cạnh tranh (90 ngày)</div>
        <div class="stat sm">{{ CONC_LABEL[p.saturation.concentration] }}</div>
        <div class="small muted">HHI {{ p.saturation.hhi }} · {{ p.saturation.channels_active_90d }} kênh hoạt động · {{ p.saturation.recent_uploads_90d }} video mới</div>
      </div>
      <div class="card kpi">
        <div class="muted small">Nhịp nội dung <span class="pill">heuristic</span></div>
        <div class="stat sm">{{ MIX_LABEL[p.topic_mix.label] }}</div>
        <div class="small muted">{{ p.topic_mix.outliers_last_60d }}/{{ p.topic_mix.outliers }} outlier đăng trong 60 ngày qua</div>
      </div>
    </div>

    <div class="grid two">
      <div class="card">
        <div class="row" style="justify-content:space-between">
          <h2>Cơ hội nội dung</h2>
          <div class="tabs">
            <button :class="{ on: oppTab === 'long_form_candidate' }" @click="oppTab = 'long_form_candidate'">Video dài</button>
            <button :class="{ on: oppTab === 'short_candidate' }" @click="oppTab = 'short_candidate'">Shorts</button>
          </div>
        </div>
        <p class="muted small">{{ p.opportunities.formula }}. Đây là điểm minh bạch từ dữ liệu, không phải xác suất thành công.</p>
        <table v-if="opps.length">
          <thead><tr><th>Chủ đề / cụm từ</th><th>Điểm</th><th>Bằng chứng</th><th>Video tiêu biểu</th></tr></thead>
          <tbody>
            <tr v-for="o in opps.slice(0, 8)" :key="o.term">
              <td><b>{{ o.term }}</b><div><span class="pill" :class="o.confidence === 'medium' ? 'ok' : ''">độ tin cậy {{ o.confidence === 'medium' ? 'vừa' : 'thấp' }}</span></div></td>
              <td class="score">
                <div class="sc">{{ o.score }}</div>
                <div class="comp" :title="Object.entries(o.components).map(([k, v]) => `${COMPONENT_LABEL[k]}: ${v}`).join('\n')">
                  <i v-for="(v, k) in o.components" :key="k" :class="k" :style="{ width: v + '%' }"></i>
                </div>
              </td>
              <td class="small">{{ ratio(o.evidence.median_ratio) }} so với trung vị kênh · {{ o.evidence.channels }} kênh · {{ o.evidence.videos }} video · {{ o.evidence.outlier_videos }} outlier</td>
              <td class="small"><a v-for="e in o.examples.slice(0, 2)" :key="e.video_id" :href="e.url" target="_blank" class="ex">{{ e.title }} <span class="muted">({{ ratio(e.ratio) }})</span></a></td>
            </tr>
          </tbody>
        </table>
        <p v-else class="muted">Chưa đủ dữ liệu cho định dạng này (cần ≥ 2 kênh dùng cùng cụm từ).</p>
        <div class="legend small muted">
          <span v-for="(l, k) in COMPONENT_LABEL" :key="k"><i :class="k"></i>{{ l }}</span>
        </div>
      </div>

      <div class="card">
        <h2>Trụ cột nội dung đề xuất</h2>
        <p class="muted small">Nhóm từ dữ liệu (cụm từ xuất hiện ở ≥ 3 video của ≥ 2 kênh). Tên và diễn giải cuối cùng do bạn hoặc AI quyết định.</p>
        <div v-for="pl in p.content_pillars" :key="pl.term" class="pillar">
          <div class="row" style="justify-content:space-between"><b>{{ pl.term }}</b><span class="muted small">{{ pl.videos }} video · {{ pl.channels }} kênh · {{ ratio(pl.median_ratio) }}</span></div>
          <a :href="pl.examples[0].url" target="_blank" class="small ex">{{ pl.examples[0].title }}</a>
        </div>
      </div>
    </div>

    <div class="grid two">
      <div class="card">
        <h2>Khán giả đang hỏi gì <span class="pill">quan sát thực tế</span></h2>
        <p class="muted small">Bình luận công khai dạng câu hỏi trên các video vượt trội nhất ({{ p.comments.comments }} bình luận đã đọc, {{ p.comments.questions_detected }} câu hỏi). Đây là lời khán giả, chưa qua AI diễn giải.</p>
        <div v-for="q in questions.slice(0, 8)" :key="q.id" class="quote">
          “{{ q.statement }}”
          <a :href="String(q.evidence[0].video_url)" target="_blank" class="muted small">↗ {{ q.evidence[0].video_title }} · {{ q.evidence[0].likes }} like</a>
        </div>
        <p v-if="!questions.length" class="muted">Chưa phát hiện câu hỏi nào.</p>
      </div>
      <div class="card">
        <h2>Kiểu tiêu đề hiệu quả</h2>
        <table>
          <thead><tr><th>Kiểu</th><th>Định dạng</th><th>Video</th><th>Trung vị so với kênh</th></tr></thead>
          <tbody>
            <template v-for="f in (['long_form_candidate', 'short_candidate'] as const)" :key="f">
              <tr v-for="t in p.title_templates[f].filter((t) => t.videos >= 3).slice(0, 4)" :key="f + t.template">
                <td>{{ TEMPLATE_LABEL[t.template] ?? t.template }}</td><td class="small muted">{{ f === 'short_candidate' ? 'Shorts' : 'Dài' }}</td>
                <td>{{ t.videos }}</td><td><b>{{ ratio(t.median_ratio) }}</b></td>
              </tr>
            </template>
          </tbody>
        </table>
        <h2 style="margin-top:16px">Hashtag lặp lại ở nhiều kênh</h2>
        <div class="chips"><span v-for="t in p.top_hashtags" :key="t.term" class="chip">#{{ t.term }} <i>{{ t.channels }}</i></span></div>
        <p class="muted small" style="margin-top:12px">Ý định tìm kiếm <span class="pill">heuristic</span>: tiêu đề kiểu tìm kiếm {{ p.intent_mix.search_led_candidates.videos }} video ({{ ratio(p.intent_mix.search_led_candidates.median_ratio) }}) · kiểu đề xuất {{ p.intent_mix.recommendation_led_candidates.videos }} video ({{ ratio(p.intent_mix.recommendation_led_candidates.median_ratio) }}). {{ p.intent_mix.note }}</p>
      </div>
    </div>

    <div class="card">
      <h2>Đối thủ đáng theo dõi</h2>
      <table>
        <thead><tr><th>Kênh</th><th>Phân loại</th><th>Subscriber</th><th>Tuổi kênh</th><th>Đăng/tuần</th><th>View/ngày (trung vị)</th><th>Khớp chủ đề</th></tr></thead>
        <tbody>
          <tr v-for="c in p.competitor_shortlist" :key="c.competitor_id">
            <td><a :href="c.url" target="_blank"><b>{{ c.channel }}</b></a></td>
            <td><span class="pill">{{ CLASS_LABEL[c.classification] }}</span></td>
            <td>{{ num(c.subscribers) }}</td>
            <td>{{ c.age_days ?? "?" }} ngày <span v-if="c.is_new_channel" class="pill ok">mới</span></td>
            <td>{{ c.uploads_per_week }}</td><td>{{ num(c.median_views_per_day) }}</td>
            <td>{{ c.topic_match_ratio != null ? Math.round(c.topic_match_ratio * 100) + "%" : "—" }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="card note small muted">
      <b>Lưu ý dữ liệu.</b> {{ p.disclaimer }} {{ p.outliers.formula }}.
      <span v-for="i in computedIns.slice(0, 2)" :key="i.id"> · {{ i.statement }}</span>
      <div style="margin-top:6px">AI: {{ p.ai.status === "not_configured" ? "chưa cấu hình — " + p.ai.note : p.ai.status }}</div>
    </div>
  </template>
</template>

<style scoped>
.head { justify-content: space-between; align-items: flex-start; }
.controls { grid-template-columns: 1.6fr 1fr; margin-bottom: 14px; }
.four { grid-template-columns: repeat(4, 1fr); margin: 10px 0 14px; }
.two { grid-template-columns: 1.5fr 1fr; margin-bottom: 14px; }
.small { font-size: 12.5px; }
.kpi .stat { margin: 6px 0 4px; }
.stat.sm { font-size: 17px; }
.unit { font-size: 12px; font-weight: 500; color: var(--muted); }
.meta { margin: 6px 0 4px; }
.empty { padding: 28px; text-align: center; color: var(--muted); }
.bar { height: 8px; background: var(--surface-2); border-radius: 99px; overflow: hidden; }
.bar i { display: block; height: 100%; background: var(--ok); }
.warnText { color: var(--warn); }
.tabs { display: flex; gap: 4px; }
.tabs button { padding: 3px 10px; font-size: 12.5px; }
.tabs button.on { background: var(--text); color: var(--bg); }
.score { width: 120px; }
.sc { font-size: 18px; font-weight: 700; font-variant-numeric: tabular-nums; }
.comp { display: flex; height: 6px; width: 100px; background: var(--surface-2); border-radius: 3px; overflow: hidden; margin-top: 4px; }
.comp i { display: block; height: 100%; max-width: 40px; }
.performance_lift { background: #d93025; } .breadth_channels { background: #e8892b; } .repeat_outliers { background: #6d4ad6; } .low_recent_supply { background: #1e7f4f; }
.legend { display: flex; gap: 12px; flex-wrap: wrap; margin-top: 10px; }
.legend i { display: inline-block; width: 10px; height: 6px; border-radius: 2px; margin-right: 4px; vertical-align: middle; }
.ex { display: block; text-decoration: none; margin-bottom: 3px; }
.ex:hover { text-decoration: underline; }
.pillar { padding: 8px 0; border-bottom: 1px dashed var(--line); }
.pillar:last-child { border-bottom: 0; }
.quote { padding: 8px 10px; background: var(--surface-2); border-radius: 8px; margin-bottom: 6px; font-size: 13px; }
.quote a { display: block; margin-top: 3px; text-decoration: none; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip { background: var(--surface-2); border-radius: 99px; padding: 2px 10px; font-size: 12.5px; }
.chip i { font-style: normal; color: var(--muted); font-size: 11px; }
.note { margin-top: 14px; line-height: 1.5; }
@media (max-width: 1100px) { .four { grid-template-columns: 1fr 1fr; } .two, .controls { grid-template-columns: 1fr; } }
</style>
