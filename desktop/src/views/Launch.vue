<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api } from "../api";
import { fmtTime } from "../format";
import WorkspacePicker from "../components/WorkspacePicker.vue";
import { FORMAT_LABEL, TEMPLATE_LABEL, dur, num, ratio, researchState, type Example } from "../research";

interface KwRef { id: number | null; phrase: string; kind: string; status: string; relevance_score: number | null; provisional: boolean | null; rank_total: number | null }
interface PlanPillar { name: string; term: string; source: string; confidence: string; note?: string; evidence: { videos?: number; channels?: number; median_ratio?: number | null; outliers?: number; format_mix?: Record<string, number> }; examples: Example[]; keywords: KwRef[] }
interface Check { id: number; key: string; section: string; title: string; instructions: string; link: string | null; user_controlled: boolean; done: boolean; done_at: string | null; done_by: string | null }
interface Plan {
  id: number; version: number; status: string; method: string; ai_status: string; brief_id: number; generated_at: string; accepted_at: string | null;
  inputs: { keywords_passed: number; keywords_failed: number; audience_questions: number; corpus_videos: number; competitors: number; fingerprint: string };
  effective: { name: string; positioning_statement: string; audience_promise: string; description: string; channel_keywords: string[] };
  user_edits: Record<string, unknown>;
  payload: {
    disclaimer: string;
    positioning: { statement: string; audience_promise: string; audience_segment: string; differentiator: { search_led: boolean; search_led_median_ratio: number | null; recommendation_led_median_ratio: number | null }; evidence: { audience_questions: number; channels_active_90d: number; concentration: string } };
    name_candidates: { name: string; rationale: string; similar_competitors: string[]; status: string; note: string }[];
    description: { text: string; char_count: number; limit: number };
    channel_keywords: { items: { phrase: string; from: string; status: string; relevance_score: number | null; rank_total: number }[]; field_text: string; char_count: number; limit: number; rule: string };
    pillars: PlanPillar[];
    exclusions: { kind: string; phrase: string | null; reason: string }[];
    visual_brief: { thumbnail_system: string[]; pillar_colors: { pillar: string; color: string }[]; assets_needed: string[]; references: (Example & { thumbnail_url: string })[]; note: string };
    playlists: { title: string; pillar: string | null; description: string }[];
    cadence: { strategy: string; long_form_per_week: number; shorts_per_week: number; backlog_split: Record<string, number>; weeks_of_backlog: number; competitor_median_uploads_per_week: number | null; rule: string };
    backlog_summary: { total: number; by_format: Record<string, number>; experiments: number; proven_patterns: number };
    ai: { status: string; note: string };
  };
  checklist: Check[]; checklist_progress: { done: number; total: number };
}
interface Idea {
  id: number; rank: number | null; source: string; title: string; format: string; target_duration_seconds: number | null; pillar: string | null;
  audience: { segment?: string | null; insight?: string; kind?: string; source?: string };
  primary_keyword: KwRef | null; secondary_keywords: KwRef[]; competitor_refs: Example[];
  pattern: { title_template: string; template_videos: number | null; template_median_ratio: number | null; topic_term: string; source: string };
  evidence: Record<string, unknown> & { opportunity_score?: number; outlier_videos?: number; channels?: number; median_ratio?: number | null };
  confidence: string; is_experiment: boolean; label: string; adaptation_plan: string; effort: string; required_assets: string[]; status: string; notes: string | null;
}

const wsId = computed(() => researchState.workspaceId);
const plan = ref<Plan | null>(null);
const history = ref<{ id: number; version: number; status: string; generated_at: string }[]>([]);
const ideas = ref<Idea[]>([]);
const tab = ref<"plan" | "ideas" | "checklist">("plan");
const fmt = ref<"" | "long_form_candidate" | "short_candidate">("");
const lbl = ref<"" | "proven_pattern" | "experiment">("");
const sel = ref<Idea | null>(null);
const err = ref(""); const info = ref(""); const busy = ref("");
const edit = ref({ positioning_statement: "", audience_promise: "", description: "", chosen_name: "" });
const manual = ref({ title: "", format: "long_form_candidate", keyword: "" });

async function load(planId?: number) {
  if (!wsId.value) return;
  err.value = "";
  try {
    history.value = await api.get(`/api/workspaces/${wsId.value}/channel-plans`);
    if (!history.value.length) { plan.value = null; ideas.value = []; return; }
    const id = planId ?? plan.value?.id ?? history.value[0].id;
    plan.value = await api.get<Plan>(`/api/workspaces/${wsId.value}/channel-plans/${history.value.some((h) => h.id === id) ? id : history.value[0].id}`);
    const r = await api.get<{ items: Idea[] }>(`/api/workspaces/${wsId.value}/content-ideas?plan_id=${plan.value.id}`);
    ideas.value = r.items;
    if (sel.value) sel.value = ideas.value.find((i) => i.id === sel.value!.id) ?? null;
    const e = plan.value.effective;
    edit.value = { positioning_statement: e.positioning_statement, audience_promise: e.audience_promise, description: e.description, chosen_name: e.name };
  } catch (e) { err.value = (e as Error).message; }
}
watch(wsId, () => { plan.value = null; sel.value = null; load(); }, { immediate: true });

async function act(label: string, fn: () => Promise<unknown>) {
  busy.value = label; err.value = ""; info.value = "";
  try { await fn(); } catch (e) { err.value = (e as Error).message; } finally { busy.value = ""; }
}
const generate = (force = false) => act("gen", async () => {
  const r = await api.post<{ created: boolean; plan: Plan }>(`/api/workspaces/${wsId.value}/channel-plan/generate`, { force });
  info.value = r.created ? `Đã tạo kế hoạch phiên bản ${r.plan.version} với ${r.plan.payload.backlog_summary.total} ý tưởng.` : "Dữ liệu chưa thay đổi nên giữ nguyên kế hoạch hiện tại. Bấm “Tạo phiên bản mới” nếu vẫn muốn tạo lại.";
  await load(r.plan.id);
});
const saveEdits = () => act("save", async () => {
  await api.patch(`/api/workspaces/${wsId.value}/channel-plans/${plan.value!.id}`, { edits: edit.value });
  info.value = "Đã lưu chỉnh sửa của bạn (bản gốc dựng từ dữ liệu vẫn được giữ).";
  await load();
});
const accept = () => act("acc", async () => {
  await api.patch(`/api/workspaces/${wsId.value}/channel-plans/${plan.value!.id}`, { edits: edit.value, status: "accepted" });
  info.value = "Đã chấp nhận kế hoạch. App không tự tạo kênh hay đổi cài đặt; hãy làm theo checklist.";
  await load();
});
const toggleCheck = (c: Check) => act("chk", async () => { await api.patch(`/api/workspaces/${wsId.value}/launch-checklist/${c.id}`, { done: !c.done }); await load(); });
const setIdea = (i: Idea, status: string) => act("idea", async () => { await api.patch(`/api/workspaces/${wsId.value}/content-ideas/${i.id}`, { status }); await load(); });
const addIdea = () => act("add", async () => {
  await api.post(`/api/workspaces/${wsId.value}/content-ideas`, { ...manual.value, keyword: manual.value.keyword || null });
  manual.value = { title: "", format: manual.value.format, keyword: "" }; await load();
});
const copy = async (t: string) => { try { await navigator.clipboard.writeText(t); info.value = "Đã sao chép."; } catch { /* clipboard may be blocked */ } };

const shown = computed(() => ideas.value.filter((i) => (!fmt.value || i.format === fmt.value) && (!lbl.value || i.label === lbl.value)));
const sections = computed(() => {
  const m = new Map<string, Check[]>();
  for (const c of plan.value?.checklist ?? []) m.set(c.section, [...(m.get(c.section) ?? []), c]);
  return [...m.entries()];
});
const kwCls = (s: string) => s === "passed" ? "ok" : s === "failed" ? "bad" : s === "provisional" ? "warn" : "";
const KW_ST: Record<string, string> = { passed: "đạt", failed: "không đạt", provisional: "tạm tính", candidate: "chưa kiểm tra", not_validated: "chưa có từ khoá" };
const SRC: Record<string, string> = { market_opportunity: "Cơ hội thị trường", pillar_x_template: "Trụ cột × kiểu tiêu đề", audience_question: "Câu hỏi khán giả", keyword_candidate: "Từ khoá ứng viên", untested_style: "Kiểu tiêu đề chưa kiểm chứng", manual: "Bạn thêm" };
const PSRC: Record<string, string> = { market_brief_pillar: "từ báo cáo thị trường", validated_keyword: "từ khoá đã đạt", seed_topic: "chủ đề hạt giống" };
const EFFORT: Record<string, string> = { low: "Thấp", medium: "Vừa", high: "Cao" };
const STRAT: Record<string, string> = { long_form: "Ưu tiên video dài", shorts: "Ưu tiên Shorts", mixed: "Cân bằng" };
const hideImg = (e: Event) => { (e.target as HTMLElement).style.display = "none"; };
</script>

<template>
  <h1>Channel Launch Studio</h1>
  <p class="sub">Kế hoạch ra mắt kênh dựng từ dữ liệu đã thu thập: định vị, tên, mô tả, từ khoá kênh, trụ cột, playlist, nhịp đăng và 30 ý tưởng đầu tiên có bằng chứng.</p>
  <WorkspacePicker />
  <div v-if="err" class="error">{{ err }}</div>
  <div v-if="info" class="info">{{ info }}</div>

  <div class="row bar">
    <div class="row">
      <button class="primary" :disabled="!!busy" @click="generate(false)">{{ busy === "gen" ? "Đang dựng kế hoạch…" : plan ? "Cập nhật từ dữ liệu mới" : "Tạo kế hoạch từ dữ liệu" }}</button>
      <button v-if="plan" :disabled="!!busy" @click="generate(true)">Tạo phiên bản mới</button>
      <select v-if="history.length > 1" :value="plan?.id" @change="load(Number(($event.target as HTMLSelectElement).value))">
        <option v-for="h in history" :key="h.id" :value="h.id">Phiên bản {{ h.version }} · {{ h.status }} · {{ fmtTime(h.generated_at) }}</option>
      </select>
    </div>
    <div v-if="plan" class="row">
      <span :class="['pill', plan.status === 'accepted' ? 'ok' : '']">{{ plan.status === "accepted" ? "Đã chấp nhận" : plan.status === "archived" ? "Đã lưu trữ" : "Bản nháp" }}</span>
      <span class="pill">Không dùng AI · quy tắc</span>
      <button :disabled="!!busy || plan.status === 'accepted'" @click="accept">Chấp nhận kế hoạch</button>
    </div>
  </div>

  <div v-if="!plan" class="card muted">Chưa có kế hoạch. Cần có báo cáo thị trường (Market Explorer) và nên kiểm tra từ khoá trước (Keyword Lab).</div>

  <template v-else>
    <div class="disc">{{ plan.payload.disclaimer }}
      <div class="tiny">Dựa trên: báo cáo thị trường #{{ plan.brief_id }} · {{ plan.inputs.corpus_videos }} video của {{ plan.inputs.competitors }} đối thủ · {{ plan.inputs.keywords_passed }} từ khoá đạt, {{ plan.inputs.keywords_failed }} không đạt · {{ plan.inputs.audience_questions }} câu hỏi khán giả · {{ fmtTime(plan.generated_at) }}</div>
    </div>

    <div class="row tabs">
      <button :class="{ on: tab === 'plan' }" @click="tab = 'plan'">Định vị & kênh</button>
      <button :class="{ on: tab === 'ideas' }" @click="tab = 'ideas'">30 ý tưởng đầu tiên <span class="muted">{{ ideas.length }}</span></button>
      <button :class="{ on: tab === 'checklist' }" @click="tab = 'checklist'">Checklist thiết lập <span class="muted">{{ plan.checklist_progress.done }}/{{ plan.checklist_progress.total }}</span></button>
    </div>

    <!-- ===================== PLAN ===================== -->
    <div v-if="tab === 'plan'" class="grid two">
      <div class="card span2">
        <h2>Định vị kênh</h2>
        <label>Câu định vị</label>
        <textarea v-model="edit.positioning_statement" rows="3"></textarea>
        <label>Lời hứa với khán giả</label>
        <textarea v-model="edit.audience_promise" rows="2"></textarea>
        <div class="tiny muted" style="margin-top:6px">
          Khán giả: {{ plan.payload.positioning.audience_segment }} · Điểm khác biệt (heuristic):
          {{ plan.payload.positioning.differentiator.search_led ? "video kiểu tìm kiếm (hỏi/giải thích) đang thắng" : "video kiểu đề xuất (gây tò mò/câu chuyện) đang thắng" }}
          ({{ ratio(plan.payload.positioning.differentiator.search_led_median_ratio) }} vs {{ ratio(plan.payload.positioning.differentiator.recommendation_led_median_ratio) }} trung vị kênh)
        </div>
      </div>

      <div class="card">
        <h2>Tên kênh gợi ý</h2>
        <div v-for="n in plan.payload.name_candidates" :key="n.name" class="nm" :class="{ chosen: edit.chosen_name === n.name }" @click="edit.chosen_name = n.name">
          <input type="radio" :checked="edit.chosen_name === n.name" />
          <div><b>{{ n.name }}</b> <span v-if="n.status === 'too_similar'" class="pill bad">gần trùng kênh đối thủ</span><span v-else-if="n.status === 'contains_competitor_name'" class="pill warn">chứa tên kênh khác</span>
            <div class="tiny muted">{{ n.rationale }}<span v-if="n.similar_competitors.length"> · kênh: {{ n.similar_competitors.join(", ") }}</span></div></div>
        </div>
        <div class="tiny muted" style="margin-top:6px">{{ plan.payload.name_candidates[0]?.note }}</div>
      </div>

      <div class="card">
        <h2>Nhịp đăng & tỷ lệ định dạng</h2>
        <div class="kpis">
          <div><div class="stat">{{ plan.payload.cadence.long_form_per_week }}</div><div class="tiny muted">video dài / tuần</div></div>
          <div><div class="stat">{{ plan.payload.cadence.shorts_per_week }}</div><div class="tiny muted">Shorts / tuần</div></div>
          <div><div class="stat">{{ plan.payload.cadence.weeks_of_backlog }}</div><div class="tiny muted">tuần nội dung trong backlog</div></div>
        </div>
        <div class="small">Chiến lược: <b>{{ STRAT[plan.payload.cadence.strategy] }}</b> · Backlog: {{ plan.payload.cadence.backlog_split.long_form_candidate }} video dài, {{ plan.payload.cadence.backlog_split.short_candidate }} Shorts · Đối thủ trung vị {{ plan.payload.cadence.competitor_median_uploads_per_week ?? "—" }} video/tuần</div>
        <div class="tiny muted">{{ plan.payload.cadence.rule }}</div>
      </div>

      <div class="card">
        <div class="row" style="justify-content:space-between"><h2 style="margin:0">Mô tả kênh</h2><button class="mini" @click="copy(edit.description)">Sao chép</button></div>
        <textarea v-model="edit.description" rows="12" style="margin-top:8px"></textarea>
        <div class="tiny" :class="edit.description.length > 1000 ? 'badT' : 'muted'">{{ edit.description.length }}/1000 ký tự</div>
      </div>

      <div class="card">
        <div class="row" style="justify-content:space-between"><h2 style="margin:0">Từ khoá kênh</h2><button class="mini" @click="copy(plan.payload.channel_keywords.field_text)">Sao chép</button></div>
        <div class="chips">
          <span v-for="k in plan.payload.channel_keywords.items" :key="k.phrase" :class="['pill', kwCls(k.status)]">{{ k.from === "hashtag" ? "#" : "" }}{{ k.phrase }} · {{ k.relevance_score }}/10</span>
        </div>
        <div class="mono field">{{ plan.payload.channel_keywords.field_text || "—" }}</div>
        <div class="tiny muted">{{ plan.payload.channel_keywords.char_count }}/{{ plan.payload.channel_keywords.limit }} ký tự · {{ plan.payload.channel_keywords.rule }}</div>
        <h3>Không làm (loại trừ)</h3>
        <div v-for="(e, i) in plan.payload.exclusions" :key="i" class="small ex"><span :class="['pill', e.kind === 'failed_keyword' ? 'bad' : '']">{{ e.kind === "failed_keyword" ? "từ khoá trượt" : e.kind === "policy" ? "nguyên tắc" : "tập trung" }}</span> {{ e.reason }}</div>
      </div>

      <div class="card span2">
        <h2>Trụ cột nội dung</h2>
        <div class="pillars">
          <div v-for="(p, i) in plan.payload.pillars" :key="p.term" class="pl" :style="{ borderTopColor: plan.payload.visual_brief.pillar_colors[i]?.color }">
            <div class="row" style="justify-content:space-between"><b>{{ p.name }}</b><span :class="['pill', p.confidence === 'medium' ? 'ok' : '']">{{ p.confidence === "medium" ? "bằng chứng vừa" : "bằng chứng yếu" }}</span></div>
            <div class="tiny muted">{{ PSRC[p.source] }}<template v-if="p.evidence.videos"> · {{ p.evidence.videos }} video · {{ p.evidence.channels }} kênh · {{ p.evidence.outliers }} outlier · {{ ratio(p.evidence.median_ratio) }} trung vị</template></div>
            <div v-if="p.keywords.length" class="chips"><span v-for="k in p.keywords" :key="k.phrase" :class="['pill', kwCls(k.status)]">{{ k.phrase }}</span></div>
            <a v-for="e in p.examples.slice(0, 2)" :key="e.video_id" :href="e.url" target="_blank" class="tiny exl">▸ {{ e.title }} <span class="muted">({{ ratio(e.ratio) }})</span></a>
          </div>
        </div>
      </div>

      <div class="card">
        <h2>Cấu trúc playlist</h2>
        <div v-for="p in plan.payload.playlists" :key="p.title" class="pls"><b>{{ p.title }}</b><div class="tiny muted">{{ p.description }}</div></div>
      </div>

      <div class="card">
        <h2>Nhận diện & hệ thống thumbnail</h2>
        <ul class="small rules"><li v-for="r in plan.payload.visual_brief.thumbnail_system" :key="r">{{ r }}</li></ul>
        <div class="chips"><span v-for="c in plan.payload.visual_brief.pillar_colors" :key="c.pillar" class="pill"><i class="sw" :style="{ background: c.color }"></i>{{ c.pillar }}</span></div>
        <div class="tiny muted">Cần chuẩn bị: {{ plan.payload.visual_brief.assets_needed.join(" · ") }}</div>
        <div class="thumbs">
          <a v-for="r in plan.payload.visual_brief.references.slice(0, 6)" :key="r.video_id" :href="r.url" target="_blank" :title="r.title">
            <img :src="r.thumbnail_url" @error="hideImg" /><span class="tiny">{{ ratio(r.ratio) }} · {{ r.channel }}</span></a>
        </div>
        <div class="tiny muted">{{ plan.payload.visual_brief.note }}</div>
      </div>

      <div class="span2 row" style="justify-content:flex-end">
        <span class="tiny muted">{{ plan.payload.ai.note }}</span>
        <button class="primary" :disabled="!!busy" @click="saveEdits">{{ busy === "save" ? "Đang lưu…" : "Lưu chỉnh sửa" }}</button>
      </div>
    </div>

    <!-- ===================== IDEAS ===================== -->
    <template v-if="tab === 'ideas'">
      <div class="row filters">
        <button v-for="f in (['', 'long_form_candidate', 'short_candidate'] as const)" :key="f" :class="{ on: fmt === f }" @click="fmt = f">
          {{ f ? FORMAT_LABEL[f] : "Tất cả định dạng" }} <span class="muted">{{ f ? ideas.filter((i) => i.format === f).length : ideas.length }}</span></button>
        <span class="sep"></span>
        <button v-for="l in (['', 'proven_pattern', 'experiment'] as const)" :key="l" :class="{ on: lbl === l }" @click="lbl = l">
          {{ l === "proven_pattern" ? "Mô thức đã chứng minh" : l === "experiment" ? "Thử nghiệm" : "Tất cả" }} <span class="muted">{{ l ? ideas.filter((i) => i.label === l).length : ideas.length }}</span></button>
      </div>
      <div class="grid split" :class="{ withDetail: sel }">
        <div class="card tablecard">
          <table>
            <thead><tr><th>#</th><th>Ý tưởng (tiêu đề tạm)</th><th>Định dạng</th><th>Từ khoá chính</th><th>Bằng chứng</th><th></th></tr></thead>
            <tbody>
              <tr v-for="i in shown" :key="i.id" :class="{ sel: sel?.id === i.id, rej: i.status === 'rejected' }" @click="sel = i">
                <td class="muted">{{ i.rank ?? "+" }}</td>
                <td><b>{{ i.title }}</b><div class="tiny muted">{{ i.pillar ?? "Ngoài trụ cột" }} · {{ SRC[i.pattern.source] ?? i.pattern.source }}</div></td>
                <td class="nowrap small">{{ i.format === "short_candidate" ? "Shorts" : "Video dài" }}<div class="tiny muted">~{{ dur(i.target_duration_seconds) }} · công {{ EFFORT[i.effort] }}</div></td>
                <td class="small">{{ i.primary_keyword?.phrase }}<div><span :class="['pill', kwCls(i.primary_keyword?.status ?? '')]">{{ KW_ST[i.primary_keyword?.status ?? ""] ?? i.primary_keyword?.status }}</span></div></td>
                <td class="small"><span :class="['pill', i.is_experiment ? 'warn' : 'ok']">{{ i.is_experiment ? "thử nghiệm" : "đã chứng minh" }}</span>
                  <div class="tiny muted">{{ i.competitor_refs.length }} video tham khảo<template v-if="i.evidence.outlier_videos != null"> · {{ i.evidence.outlier_videos }} outlier</template></div></td>
                <td class="nowrap" @click.stop>
                  <button class="mini" :class="{ on: i.status === 'selected' }" @click="setIdea(i, i.status === 'selected' ? 'proposed' : 'selected')">{{ i.status === "selected" ? "✓ Đã chọn" : "Chọn" }}</button>
                  <button class="mini" @click="setIdea(i, i.status === 'rejected' ? 'proposed' : 'rejected')">{{ i.status === "rejected" ? "Khôi phục" : "Bỏ" }}</button>
                </td>
              </tr>
            </tbody>
          </table>
          <div class="row addi">
            <input v-model="manual.title" placeholder="Thêm ý tưởng của bạn…" style="flex:1;min-width:200px" />
            <select v-model="manual.format"><option value="long_form_candidate">Video dài</option><option value="short_candidate">Shorts</option></select>
            <input v-model="manual.keyword" placeholder="Từ khoá (tuỳ chọn)" style="width:160px" />
            <button :disabled="!manual.title || !!busy" @click="addIdea">Thêm</button>
          </div>
        </div>

        <div v-if="sel" class="card det">
          <div class="row" style="justify-content:space-between"><h2 style="margin:0">{{ sel.title }}</h2><button class="mini" @click="sel = null">Đóng</button></div>
          <div class="tiny muted">Tiêu đề tạm, dựng theo mẫu. Hãy viết lại theo giọng của bạn.</div>
          <div class="row" style="margin-top:8px">
            <span :class="['pill', sel.is_experiment ? 'warn' : 'ok']">{{ sel.is_experiment ? "Thử nghiệm, chưa phải mô thức đã thắng" : "Mô thức đã chứng minh" }}</span>
            <span class="pill">{{ FORMAT_LABEL[sel.format] }} · ~{{ dur(sel.target_duration_seconds) }}</span>
            <span class="pill">Độ tin cậy: {{ sel.confidence }}</span>
          </div>
          <h3>Khán giả & insight</h3>
          <div class="small">{{ sel.audience.segment ?? "—" }}</div>
          <div class="small quote" v-if="sel.audience.insight">{{ sel.audience.kind === "observed" ? "Bình luận thật: " : "Tính toán: " }}“{{ sel.audience.insight }}”</div>
          <h3>Từ khoá</h3>
          <div class="chips">
            <span v-if="sel.primary_keyword" :class="['pill', kwCls(sel.primary_keyword.status)]">chính: {{ sel.primary_keyword.phrase }} · {{ KW_ST[sel.primary_keyword.status] ?? sel.primary_keyword.status }}<template v-if="sel.primary_keyword.relevance_score != null">&nbsp;{{ sel.primary_keyword.relevance_score }}/10</template></span>
            <span v-for="k in sel.secondary_keywords" :key="k.phrase" :class="['pill', kwCls(k.status)]">{{ k.kind === "hashtag" && !k.phrase.startsWith("#") ? "#" : "" }}{{ k.phrase }} · {{ KW_ST[k.status] ?? k.status }}</span>
          </div>
          <h3>Mô thức đang thắng</h3>
          <div class="small">Kiểu tiêu đề: <b>{{ TEMPLATE_LABEL[sel.pattern.title_template] ?? (sel.pattern.title_template === "audience_question" ? "Trả lời câu hỏi khán giả" : sel.pattern.title_template) }}</b>
            <template v-if="sel.pattern.template_videos"> · {{ sel.pattern.template_videos }} video · {{ ratio(sel.pattern.template_median_ratio) }} trung vị kênh</template></div>
          <div class="small" v-if="sel.evidence.opportunity_score != null">Điểm cơ hội {{ sel.evidence.opportunity_score }}/100 · {{ sel.evidence.channels }} kênh · {{ sel.evidence.outlier_videos }} outlier · {{ ratio(sel.evidence.median_ratio as number) }} trung vị</div>
          <h3>Video đối thủ tham khảo</h3>
          <a v-for="r in sel.competitor_refs" :key="r.video_id" :href="r.url" target="_blank" class="ref small">▸ {{ r.title }} <span class="muted tiny">{{ r.channel }} · {{ num(r.views) }} view · {{ ratio(r.ratio) }}</span></a>
          <div v-if="!sel.competitor_refs.length" class="muted small">Chưa có video tham khảo, nên đây là thử nghiệm.</div>
          <h3>Cách làm khác đi (không sao chép)</h3>
          <div class="small">{{ sel.adaptation_plan }}</div>
          <h3>Công sức & tài nguyên</h3>
          <div class="small">Mức công: <b>{{ EFFORT[sel.effort] }}</b></div>
          <div class="chips"><span v-for="a in sel.required_assets" :key="a" class="pill">{{ a }}</span></div>
        </div>
      </div>
    </template>

    <!-- ===================== CHECKLIST ===================== -->
    <div v-if="tab === 'checklist'" class="card">
      <p class="small muted" style="margin-top:0">Các bước này do bạn tự làm trên YouTube. App không tạo kênh, không đăng ký tên và không đổi thương hiệu hay quyền truy cập.</p>
      <div v-for="[sec, items] in sections" :key="sec">
        <h3>{{ sec }}</h3>
        <div v-for="c in items" :key="c.id" class="ck" :class="{ done: c.done }">
          <input type="checkbox" :checked="c.done" :disabled="!!busy" @change="toggleCheck(c)" />
          <div><b>{{ c.title }}</b><div class="tiny muted">{{ c.instructions }}</div>
            <div class="tiny"><a v-if="c.link" :href="c.link" target="_blank">{{ c.link }}</a><span v-if="c.done" class="muted"> · xong {{ fmtTime(c.done_at!) }} bởi {{ c.done_by }}</span></div></div>
        </div>
      </div>
    </div>
  </template>
</template>

<style scoped>
.bar { justify-content: space-between; margin-bottom: 12px; }
.info { background: var(--ok-soft); color: var(--ok); padding: 10px 14px; border-radius: 8px; margin-bottom: 12px; }
.disc { background: var(--warn-soft); color: var(--text); padding: 10px 14px; border-radius: 8px; margin-bottom: 12px; font-size: 13px; }
.tabs, .filters { margin-bottom: 12px; gap: 6px; }
.tabs button, .filters button { padding: 5px 14px; border-radius: 99px; font-size: 13px; }
.sep { width: 1px; height: 20px; background: var(--line); margin: 0 4px; }
.two { grid-template-columns: 1fr 1fr; align-items: start; }
.span2 { grid-column: 1 / -1; }
textarea { width: 100%; box-sizing: border-box; font-family: inherit; }
.small { font-size: 12.5px; } .tiny { font-size: 11.5px; }
.mini { padding: 2px 8px; font-size: 12px; }
.badT { color: var(--bad); }
h3 { font-size: 13.5px; margin: 14px 0 6px; }
.nm { display: flex; gap: 8px; align-items: flex-start; padding: 6px; border-radius: 8px; cursor: pointer; }
.nm:hover, .nm.chosen { background: var(--surface-2); }
.nm input, .ck input { width: auto; flex: none; margin-top: 3px; }
.bar select { width: auto; }
.kpis { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-bottom: 8px; }
.chips { display: flex; flex-wrap: wrap; gap: 4px; margin: 6px 0; }
.field { background: var(--surface-2); padding: 8px; border-radius: 6px; margin: 6px 0; word-break: break-word; }
.ex { margin: 4px 0; }
.pillars { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 10px; }
.pl { border: 1px solid var(--line); border-top: 4px solid var(--line); border-radius: 8px; padding: 10px; }
.exl, .ref { display: block; text-decoration: none; margin-top: 3px; }
.exl:hover, .ref:hover { text-decoration: underline; }
.pls { padding: 5px 0; border-bottom: 1px dashed var(--line); }
.rules { margin: 0 0 8px; padding-left: 18px; }
.sw { width: 10px; height: 10px; border-radius: 3px; display: inline-block; }
.thumbs { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; margin: 8px 0; }
.thumbs a { text-decoration: none; }
.thumbs img { width: 100%; aspect-ratio: 16/9; object-fit: cover; border-radius: 6px; background: var(--surface-2); }
.split { grid-template-columns: 1fr; }
.split.withDetail { grid-template-columns: 1.25fr 1fr; align-items: start; }
.tablecard { padding: 0; overflow: auto; }
tbody tr { cursor: pointer; }
tbody tr:hover, tr.sel { background: var(--surface-2); }
tr.rej { opacity: .45; }
.nowrap { white-space: nowrap; }
.det { position: sticky; top: 16px; max-height: calc(100vh - 40px); overflow: auto; }
.quote { border-left: 3px solid var(--line); padding-left: 8px; margin-top: 4px; }
.addi { padding: 10px; border-top: 1px solid var(--line); }
.ck { display: flex; gap: 10px; align-items: flex-start; padding: 8px 0; border-bottom: 1px dashed var(--line); }
.ck.done b { text-decoration: line-through; color: var(--muted); }
</style>
