<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api } from "../api";
import { fmtTime } from "../format";
import WorkspacePicker from "../components/WorkspacePicker.vue";
import { num, researchState } from "../research";

interface Rel { audit_id: number; score: number; same_topic: number; related_topic: number; not_relevant: number; uncertain: number; inspected: number; passed: boolean; provisional: boolean; threshold: number; executed_at: string; is_mock: boolean; audits_total: number }
interface Vidiq { source: string; status: string; metrics: Record<string, number | string | string[]>; unavailable_fields: string[]; definitions: Record<string, string>; geography: string | null; note: string | null; retrieved_at: string; is_mock: boolean }
interface Kw {
  id: number; kind: string; phrase: string; normalized: string; variants: string[]; status: string;
  evidence: { median_ratio?: number | null; channels?: number; videos?: number; outlier_videos?: number };
  sources: { type: string; ref: string; original: string; detail: Record<string, unknown> }[];
  youtube_relevance: Rel | null; vidiq: Vidiq | null;
  ranking: { total: number; coverage_pct: number; confidence: string; components: Record<string, number | null>; component_max: Record<string, number> };
}
interface AuditResult { rank: number; video_id: string; url: string; title: string; channel_title: string; classification: string; reason: string }
interface Audit { id: number; query: string; region_code: string; relevance_language: string; search_mode: string; note: string; inspected: number; same_topic: number; related_topic: number; not_relevant: number; uncertain: number; score: number; threshold: number; passed: boolean; provisional: boolean; executed_at: string; quota_cost: number; formula: string; results: AuditResult[] }

const items = ref<Kw[]>([]);
const threshold = ref(5);
const formula = ref("");
const filter = ref<"all" | "passed" | "pending" | "failed">("all");
const sel = ref<Kw | null>(null);
const audits = ref<Audit[]>([]);
const err = ref("");
const busy = ref("");
const info = ref("");
const manual = ref("");
const checked = ref<number[]>([]);
const showImport = ref(false);
const csv = ref("");
const vidiqStatus = ref<{ direct_api: string; direct_api_note: string } | null>(null);
const wsId = computed(() => researchState.workspaceId);

async function load() {
  if (!wsId.value) return;
  err.value = "";
  try {
    const [r, v] = await Promise.all([
      api.get<{ items: Kw[]; threshold: number; formula: string }>(`/api/workspaces/${wsId.value}/keywords`),
      api.get<{ direct_api: string; direct_api_note: string }>("/api/integrations/vidiq/status"),
    ]);
    items.value = r.items; threshold.value = r.threshold; formula.value = r.formula; vidiqStatus.value = v;
    if (sel.value) sel.value = items.value.find((i) => i.id === sel.value!.id) ?? null;
  } catch (e) { err.value = (e as Error).message; }
}
watch(wsId, () => { sel.value = null; checked.value = []; load(); }, { immediate: true });

async function act(label: string, fn: () => Promise<unknown>) {
  busy.value = label; err.value = ""; info.value = "";
  try { await fn(); await load(); } catch (e) { err.value = (e as Error).message; } finally { busy.value = ""; }
}
const generate = () => act("gen", async () => {
  const r = await api.post<{ created: number; total: number; audience_links: number }>(`/api/workspaces/${wsId.value}/keywords/generate`);
  info.value = `Đã thêm ${r.created} ứng viên mới (tổng ${r.total}), ${r.audience_links} liên kết với câu hỏi khán giả.`;
});
const validate = (ids?: number[]) => act("val", async () => {
  const r = await api.post<{ audited: number; passed: number; provisional: number; quota_units_used: number; error: string | null }>(
    `/api/workspaces/${wsId.value}/keywords/validate`, ids?.length ? { candidate_ids: ids, include_audited: true } : { limit: 5 });
  info.value = `Đã kiểm tra ${r.audited} từ khoá: ${r.passed} đạt, ${r.provisional} tạm tính · tốn ${r.quota_units_used} quota.` + (r.error ? ` Dừng vì: ${r.error}` : "");
  checked.value = [];
  if (sel.value) await openAudit(sel.value);
});
const addManual = () => act("add", async () => { await api.post(`/api/workspaces/${wsId.value}/keywords`, { phrase: manual.value }); manual.value = ""; });
const archive = (k: Kw) => act("arch", async () => { await api.patch(`/api/workspaces/${wsId.value}/keywords/${k.id}`, { status: "archived" }); sel.value = null; });
const rescore = (k: Kw) => act("vidiq", () => api.post(`/api/workspaces/${wsId.value}/keywords/${k.id}/vidiq-rescore`));
const importCsv = () => act("imp", async () => {
  const r = await api.post<{ rows: number; matched_candidates: number; fields_present: string[]; fields_missing: string[] }>(`/api/workspaces/${wsId.value}/vidiq/import`, { csv: csv.value });
  info.value = `Đã nhập ${r.rows} dòng vidIQ, khớp ${r.matched_candidates} ứng viên. Có cột: ${r.fields_present.join(", ") || "—"}. Không có: ${r.fields_missing.join(", ")}.`;
  showImport.value = false; csv.value = "";
});
async function openAudit(k: Kw) {
  sel.value = k; audits.value = [];
  if (k.youtube_relevance) audits.value = await api.get<Audit[]>(`/api/workspaces/${wsId.value}/keywords/${k.id}/search-audits`);
}

const shown = computed(() => items.value.filter((k) => {
  const r = k.youtube_relevance;
  if (filter.value === "passed") return r?.passed;
  if (filter.value === "pending") return !r;
  if (filter.value === "failed") return r && !r.passed;
  return true;
}));
const counts = computed(() => ({
  all: items.value.length,
  passed: items.value.filter((k) => k.youtube_relevance?.passed).length,
  pending: items.value.filter((k) => !k.youtube_relevance).length,
  failed: items.value.filter((k) => k.youtube_relevance && !k.youtube_relevance.passed).length,
}));
const SRC: Record<string, string> = { competitor_term: "Từ lặp ở video đối thủ", breakout_hashtag: "Hashtag video bùng nổ", competitor_tag: "Tag công khai của đối thủ", audience_question: "Câu hỏi khán giả", manual: "Bạn thêm" };
const CLS: Record<string, string> = { same_topic: "Cùng chủ đề", related_topic: "Liên quan", not_relevant: "Không liên quan", uncertain: "Chưa chắc" };
const COMP: Record<string, string> = { youtube_relevance: "Liên quan YouTube", vidiq_demand: "Nhu cầu (vidIQ)", vidiq_low_competition: "Cạnh tranh thấp (vidIQ)", competitor_outliers: "Outlier đối thủ", audience_fit: "Câu hỏi khán giả" };
const METRIC: Record<string, string> = { search_volume: "Lượt tìm/tháng (ước tính)", competition: "Cạnh tranh", overall_score: "Điểm tổng vidIQ", trend: "Xu hướng", related_keywords: "Từ liên quan" };
const srcTypes = (k: Kw) => [...new Set(k.sources.map((s) => s.type))];
const toggle = (id: number) => { checked.value = checked.value.includes(id) ? checked.value.filter((x) => x !== id) : [...checked.value, id]; };
</script>

<template>
  <h1>Keyword Lab</h1>
  <p class="sub">Từ khoá và hashtag lấy từ dữ liệu đối thủ, rồi kiểm chứng bằng 10 kết quả tìm kiếm YouTube thật. Đạt khi điểm &gt; {{ threshold }}/10 (≥ {{ Math.floor(threshold) + 1 }} kết quả cùng chủ đề).</p>
  <WorkspacePicker />
  <div v-if="err" class="error">{{ err }}</div>
  <div v-if="info" class="info">{{ info }}</div>

  <div class="row bar">
    <div class="row">
      <button class="primary" :disabled="!!busy" @click="generate">{{ busy === "gen" ? "Đang tạo…" : "Tạo ứng viên từ dữ liệu" }}</button>
      <button :disabled="!!busy" @click="validate(checked.length ? checked : undefined)">
        {{ busy === "val" ? "Đang tìm trên YouTube…" : checked.length ? `Kiểm tra ${checked.length} đã chọn` : "Kiểm tra 5 ứng viên tốt nhất" }}
      </button>
      <span class="muted small">~101 quota / từ khoá</span>
    </div>
    <div class="row">
      <input v-model="manual" placeholder="Thêm từ khoá hoặc #hashtag" style="width:220px" @keyup.enter="manual && addManual()" />
      <button :disabled="!manual || !!busy" @click="addManual">Thêm</button>
      <button @click="showImport = !showImport">Nhập file vidIQ</button>
    </div>
  </div>

  <div v-if="showImport" class="card imp">
    <h2>Nhập dữ liệu từ vidIQ</h2>
    <p class="muted small">{{ vidiqStatus?.direct_api_note }} Dán nội dung CSV xuất từ tài khoản vidIQ của bạn (cột Keyword bắt buộc; Search Volume, Competition, Overall… nếu có). Cột nào không có sẽ để trống, không tự điền.</p>
    <textarea v-model="csv" rows="5" placeholder="Keyword,Search Volume,Competition&#10;hố đen,12400,37"></textarea>
    <div class="row" style="margin-top:8px"><button class="primary" :disabled="!csv || !!busy" @click="importCsv">Nhập</button></div>
  </div>

  <div class="row filters">
    <button v-for="f in (['all', 'passed', 'pending', 'failed'] as const)" :key="f" :class="{ on: filter === f }" @click="filter = f">
      {{ { all: "Tất cả", passed: `Đạt > ${threshold}/10`, pending: "Chưa kiểm tra", failed: "Không đạt" }[f] }} <span class="muted">{{ counts[f] }}</span>
    </button>
  </div>

  <div class="grid split" :class="{ withDetail: sel }">
    <div class="card tablecard">
      <table>
        <thead><tr><th></th><th>Từ khoá</th><th>Nguồn</th><th>Liên quan YouTube</th><th>vidIQ</th><th class="nowrap">Điểm</th></tr></thead>
        <tbody>
          <tr v-for="k in shown" :key="k.id" :class="{ sel: sel?.id === k.id }" @click="openAudit(k)">
            <td @click.stop><input type="checkbox" :checked="checked.includes(k.id)" @change="toggle(k.id)" /></td>
            <td><b>{{ k.phrase }}</b><div class="muted tiny" v-if="k.evidence.median_ratio != null">đối thủ: {{ k.evidence.channels }} kênh · {{ k.evidence.videos }} video · {{ k.evidence.median_ratio?.toFixed(1) }}× trung vị</div></td>
            <td class="tiny">{{ srcTypes(k).map((t) => SRC[t] ?? t).join(" · ") }}</td>
            <td>
              <template v-if="k.youtube_relevance">
                <div class="rel">
                  <b :class="k.youtube_relevance.passed ? 'okT' : 'badT'">{{ k.youtube_relevance.score }}/10</b>
                  <span class="dots"><i v-for="n in 10" :key="n" :class="n <= k.youtube_relevance.same_topic ? 'same' : n <= k.youtube_relevance.same_topic + k.youtube_relevance.related_topic ? 'rel' : n <= k.youtube_relevance.inspected ? 'no' : 'none'"></i></span>
                </div>
                <span v-if="k.youtube_relevance.provisional" class="pill warn">tạm tính · {{ k.youtube_relevance.inspected }} kết quả</span>
              </template>
              <span v-else class="muted small">chưa kiểm tra</span>
            </td>
            <td class="small">
              <template v-if="k.vidiq?.status === 'ok'"><span v-for="(v, m) in k.vidiq.metrics" :key="m" class="vm">{{ METRIC[m] ?? m }}: <b>{{ typeof v === 'number' ? num(v) : v }}</b></span></template>
              <span v-else-if="k.vidiq" class="muted">{{ k.vidiq.status === "not_found" ? "vidIQ không có dữ liệu" : "chưa kết nối" }}</span>
              <span v-else class="muted">—</span>
            </td>
            <td class="nowrap"><b class="big">{{ k.ranking.total }}</b><div class="muted tiny">phủ {{ k.ranking.coverage_pct }}%</div></td>
          </tr>
        </tbody>
      </table>
      <p v-if="!shown.length" class="muted" style="padding:16px">Chưa có ứng viên. Bấm “Tạo ứng viên từ dữ liệu” (cần có báo cáo thị trường ở Market Explorer).</p>
    </div>

    <div v-if="sel" class="card det">
      <div class="row" style="justify-content:space-between">
        <h2 style="margin:0">{{ sel.phrase }}</h2>
        <div class="row"><button class="mini" @click="validate([sel.id])" :disabled="!!busy">Kiểm tra lại</button><button class="mini" @click="archive(sel)">Lưu trữ</button><button class="mini" @click="sel = null">Đóng</button></div>
      </div>
      <div class="muted tiny">Biến thể gốc: {{ sel.variants.join(" · ") }}</div>

      <h3>Điểm xếp hạng: {{ sel.ranking.total }} <span class="muted">(trên {{ sel.ranking.coverage_pct }} điểm có dữ liệu)</span></h3>
      <div v-for="(v, c) in sel.ranking.components" :key="c" class="comp">
        <span>{{ COMP[c] }}</span>
        <span class="cbar"><i :style="{ width: v == null ? '0' : (v / sel.ranking.component_max[c] * 100) + '%' }"></i></span>
        <span class="tiny">{{ v == null ? "không có dữ liệu" : `${v} / ${sel.ranking.component_max[c]}` }}</span>
      </div>
      <div class="muted tiny">{{ formula }}</div>

      <h3>vidIQ</h3>
      <div v-if="sel.vidiq" class="small">
        <div>Nguồn: {{ sel.vidiq.source === "vidiq_export" ? "file export vidIQ của bạn" : sel.vidiq.source === "mock" ? "MOCK" : "không có" }} · {{ sel.vidiq.geography ?? "vùng không rõ" }} · {{ fmtTime(sel.vidiq.retrieved_at) }}</div>
        <div v-for="(v, m) in sel.vidiq.metrics" :key="m">{{ METRIC[m] ?? m }}: <b>{{ v }}</b> <span class="muted tiny">— {{ sel.vidiq.definitions[m] }}</span></div>
        <div class="muted tiny">Không có (không tự điền): {{ sel.vidiq.unavailable_fields.map((f) => METRIC[f] ?? f).join(", ") || "—" }}</div>
        <div v-if="sel.vidiq.note" class="muted tiny">{{ sel.vidiq.note }}</div>
      </div>
      <div class="row" style="margin-top:6px">
        <button class="mini" :disabled="!sel.youtube_relevance?.passed || !!busy" @click="rescore(sel)">Chấm lại bằng vidIQ</button>
        <span class="muted tiny" v-if="!sel.youtube_relevance?.passed">Chỉ dành cho từ khoá đã đạt kiểm tra YouTube.</span>
      </div>

      <template v-for="(a, idx) in audits.slice(0, 1)" :key="a.id">
        <h3>10 kết quả YouTube · {{ a.score }}/10 {{ a.passed ? "· ĐẠT" : "· KHÔNG ĐẠT" }}</h3>
        <div class="muted tiny">Truy vấn “{{ a.query }}” · {{ a.region_code }} / {{ a.relevance_language }} · {{ fmtTime(a.executed_at) }} · {{ a.quota_cost }} quota · {{ a.formula }}</div>
        <div class="muted tiny" style="margin-bottom:6px">{{ a.note }}</div>
        <div v-for="r in a.results" :key="r.rank" class="res">
          <span class="rk">{{ r.rank }}</span>
          <span :class="['pill', r.classification === 'same_topic' ? 'ok' : r.classification === 'related_topic' ? 'warn' : '']">{{ CLS[r.classification] }}</span>
          <div><a :href="r.url" target="_blank">{{ r.title }}</a><div class="muted tiny">{{ r.channel_title }} · {{ r.reason }}</div></div>
        </div>
        <div v-if="audits.length > 1" class="muted tiny" style="margin-top:6px">Lịch sử: {{ audits.map((x) => `${x.score}/10 (${fmtTime(x.executed_at)})`).join(" · ") }}</div>
        <span v-if="idx < 0"></span>
      </template>

      <h3>Nguồn gốc</h3>
      <div v-for="(s, i) in sel.sources" :key="i" class="tiny src">
        <b>{{ SRC[s.type] ?? s.type }}</b>
        <span v-if="s.detail.question"> — “{{ s.detail.question }}”</span>
        <span v-else-if="s.detail.note"> — {{ s.detail.note }}</span>
        <span v-else class="muted"> — {{ s.ref }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.bar { justify-content: space-between; margin-bottom: 12px; }
.filters { margin-bottom: 12px; gap: 6px; }
.filters button { padding: 4px 12px; border-radius: 99px; font-size: 13px; }
.info { background: var(--ok-soft); color: var(--ok); padding: 10px 14px; border-radius: 8px; margin-bottom: 12px; }
.imp { margin-bottom: 12px; }
.split { grid-template-columns: 1fr; }
.split.withDetail { grid-template-columns: 1.1fr 1fr; align-items: start; }
.tablecard { padding: 0; overflow: auto; }
tbody tr { cursor: pointer; }
tbody tr:hover, tr.sel { background: var(--surface-2); }
.small { font-size: 12.5px; } .tiny { font-size: 11.5px; }
.mini { padding: 2px 8px; font-size: 12px; }
.rel { display: flex; gap: 8px; align-items: center; }
.okT { color: var(--ok); } .badT { color: var(--bad); }
.dots { display: inline-flex; gap: 2px; }
.dots i { width: 7px; height: 12px; border-radius: 2px; background: var(--surface-2); border: 1px solid var(--line); }
.dots i.same { background: var(--ok); border-color: var(--ok); }
.dots i.rel { background: var(--warn); border-color: var(--warn); }
.dots i.no { background: var(--line); }
.dots i.none { background: transparent; border-style: dashed; }
.vm { display: block; }
.nowrap { white-space: nowrap; }
.big { font-size: 16px; }
.det { position: sticky; top: 16px; max-height: calc(100vh - 40px); overflow: auto; }
h3 { font-size: 13.5px; margin: 16px 0 6px; }
.comp { display: grid; grid-template-columns: 150px 1fr 110px; gap: 8px; align-items: center; font-size: 12.5px; margin: 3px 0; }
.cbar { height: 6px; background: var(--surface-2); border-radius: 3px; overflow: hidden; }
.cbar i { display: block; height: 100%; background: var(--ok); }
.res { display: grid; grid-template-columns: 18px 104px 1fr; gap: 8px; align-items: start; padding: 5px 0; border-bottom: 1px dashed var(--line); font-size: 13px; }
.res a { text-decoration: none; } .res a:hover { text-decoration: underline; }
.rk { color: var(--muted); font-variant-numeric: tabular-nums; }
.src { padding: 2px 0; }
textarea { font-family: inherit; }
</style>
