<script setup lang="ts">
// "Kênh mới": research first (competitors, market, keywords, channel plan), then choose name/description/tags, then create.
// The channel lives as a draft workspace while researching, so nothing runs in the background until it is created.
import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api, ApiError, type Workspace } from "../api";
import { store } from "../store";
import { num } from "../research";
import { slugify } from "../format";
import AccountProfile from "../components/AccountProfile.vue";

interface Check { id: number; key: string; section: string; title: string; instructions: string; link: string | null; done: boolean }
interface NameCand { name: string; rationale: string; similar_competitors: string[]; status: string }
interface Plan {
  id: number; status: string;
  effective: { name: string; description: string; channel_keywords: string[]; positioning_statement: string };
  payload: {
    name_candidates: NameCand[];
    description: { limit: number };
    pillars: { name: string }[];
    cadence: { long_form_per_week: number; shorts_per_week: number; competitor_median_uploads_per_week: number | null };
  };
  checklist: Check[];
}
interface Comp { id: number; channel: { title: string; url: string; subscribers: number | null; age_days: number | null; video_count: number | null }; classification: string; relevance_score: number }
interface BriefLite { corpus: { videos: number; channels: number }; payload: { saturation: { concentration: string; channels_active_90d: number; median_uploads_per_week: number | null; new_channels_le_90d: number }; format_mix: { share_pct: Record<string, number | null> } } }

const route = useRoute();
const router = useRouter();
const MARKETS: [string, string, string][] = [["VN", "vi", "Việt Nam"], ["US", "en", "Mỹ"], ["GB", "en", "Anh"], ["JP", "ja", "Nhật"],
  ["KR", "ko", "Hàn Quốc"], ["TH", "th", "Thái Lan"], ["ID", "id", "Indonesia"], ["PH", "en", "Philippines"], ["IN", "en", "Ấn Độ"]];
const LANGS: [string, string][] = [["vi", "Tiếng Việt"], ["en", "Tiếng Anh"], ["ja", "Tiếng Nhật"], ["ko", "Tiếng Hàn"], ["th", "Tiếng Thái"], ["id", "Tiếng Indonesia"]];
const CONC: Record<string, string> = { fragmented: "phân tán, dễ chen chân", moderately_concentrated: "vừa phải", concentrated: "tập trung vào vài kênh lớn", unknown: "chưa rõ" };
const STATUS: Record<string, [string, string]> = { needs_check: ["Cần kiểm tra trùng", "warn"], too_similar: ["Quá giống đối thủ", "bad"], contains_competitor_name: ["Chứa tên đối thủ", "bad"] };

const step = ref<1 | 2 | 3>(1);
const ws = ref<Workspace | null>(null);
const form = ref({ topics: "", market_country: "VN", language: "vi", content_strategy: "long_form" });
const tasks = ref<{ key: string; label: string; state: "todo" | "run" | "ok" | "fail"; note: string }[]>([]);
const err = ref("");
const busy = ref(false);
const plan = ref<Plan | null>(null);
const comps = ref<Comp[]>([]);
const brief = ref<BriefLite | null>(null);
const pick = ref({ name: "", custom: "", description: "", keywords: "" });
const copied = ref("");

const finalName = computed(() => (pick.value.name === "__custom" ? pick.value.custom : pick.value.name).trim());
const onMarket = () => { const m = MARKETS.find((x) => x[0] === form.value.market_country); if (m) form.value.language = m[1]; };
const ytSearch = (n: string) => `https://www.youtube.com/results?search_query=${encodeURIComponent(n)}&sp=EgIQAg%253D%253D`;

const STEPS = [
  ["create", "Tạo hồ sơ nháp"], ["discover", "Tìm đối thủ trên YouTube"], ["analyze", "Phân tích thị trường và bình luận khán giả"],
  ["keywords", "Tạo danh sách từ khoá"], ["plan", "Đề xuất tên, mô tả, tag, trụ cột nội dung"],
] as const;

async function runResearch() {
  const topics = form.value.topics.split(/[,\n]/).map((t) => t.trim()).filter(Boolean);
  if (!topics.length) return;
  err.value = ""; busy.value = true;
  tasks.value = STEPS.map(([key, label]) => ({ key, label, state: "todo", note: "" }));
  const t = (k: string) => tasks.value.find((x) => x.key === k)!;
  const doStep = async (k: string, fn: () => Promise<string | void>) => {
    t(k).state = "run";
    try { t(k).note = (await fn()) || ""; t(k).state = "ok"; } catch (e) { t(k).state = "fail"; t(k).note = (e as Error).message; throw e; }
  };
  try {
    await doStep("create", async () => {
      if (ws.value) {
        ws.value = await api.patch<Workspace>(`/api/workspaces/${ws.value.id}`, { market_country: form.value.market_country, language: form.value.language, content_strategy: form.value.content_strategy });
      } else {
        const body = { name: `Nháp · ${topics[0]}`.slice(0, 200), market_country: form.value.market_country, language: form.value.language,
          content_strategy: form.value.content_strategy, timezone: "Asia/Ho_Chi_Minh", status: "draft" };
        for (let i = 0; i < 5; i++) {
          const slug = `nhap-${slugify(topics[0]).slice(0, 50)}-${Math.random().toString(36).slice(2, 6)}`;
          try { ws.value = await api.post<Workspace>("/api/workspaces", { ...body, slug }); break; } catch (e) {
            if (!(e instanceof ApiError && e.code === "duplicate_slug") || i === 4) throw e;
          }
        }
        router.replace({ query: { ws: String(ws.value!.id) } });
        store.refresh();
      }
      await api.put(`/api/workspaces/${ws.value!.id}/settings`, { seed_topics: topics });
    });
    const id = ws.value!.id;
    await doStep("discover", async () => {
      const r = await api.post<{ stats: Record<string, number> | null }>(`/api/workspaces/${id}/competitors/discover`, { max_queries: Math.min(topics.length + 1, 5), channels_per_run: 15 });
      const s = r.stats || {};
      return `${s.channels_found ?? "?"} kênh xuất hiện, ${s.competitors_created ?? 0} đối thủ mới`;
    });
    await doStep("analyze", async () => { await api.post(`/api/workspaces/${id}/market/analyze`, { include_comments: true, comment_videos: 5 }); });
    await doStep("keywords", async () => {
      const r = await api.post<{ created: number; total: number }>(`/api/workspaces/${id}/keywords/generate`);
      return `${r.total} từ khoá`;
    });
    await doStep("plan", async () => { await api.post(`/api/workspaces/${id}/channel-plan/generate`, { force: true }); });
    await loadResults();
    step.value = 2;
  } catch { /* the failed step shows its error */ } finally { busy.value = false; }
}

async function loadResults() {
  const id = ws.value!.id;
  const [p, c, b] = await Promise.all([
    api.get<Plan>(`/api/workspaces/${id}/channel-plan`),
    api.get<Comp[]>(`/api/workspaces/${id}/competitors`),
    api.get<BriefLite | null>(`/api/workspaces/${id}/market/briefs/latest`),
  ]);
  plan.value = p; brief.value = b;
  comps.value = c.filter((x) => x.classification === "direct" || x.classification === "adjacent").sort((x, y) => y.relevance_score - x.relevance_score).slice(0, 8);
  const cands = p.payload.name_candidates || [];
  pick.value = {
    name: cands.find((n) => n.status === "needs_check")?.name || cands[0]?.name || "__custom", custom: "",
    description: p.effective.description || "", keywords: (p.effective.channel_keywords || []).join(", "),
  };
}

async function createChannel() {
  if (!ws.value || !plan.value || !finalName.value) return;
  err.value = ""; busy.value = true;
  try {
    const kws = pick.value.keywords.split(",").map((k) => k.trim()).filter(Boolean);
    await api.patch(`/api/workspaces/${ws.value.id}/channel-plans/${plan.value.id}`,
      { edits: { chosen_name: finalName.value, description: pick.value.description, channel_keywords: kws }, status: "accepted" });
    ws.value = await api.patch<Workspace>(`/api/workspaces/${ws.value.id}`, { name: finalName.value, description: pick.value.description.split("\n")[0].slice(0, 300), status: "active" });
    plan.value = await api.get<Plan>(`/api/workspaces/${ws.value.id}/channel-plan`);
    await store.refresh();
    step.value = 3;
  } catch (e) { err.value = (e as Error).message; } finally { busy.value = false; }
}

async function discard() {
  if (!ws.value || !confirm("Bỏ kênh nháp này? Dữ liệu nghiên cứu được lưu trữ, không hiện nữa.")) return;
  await api.patch(`/api/workspaces/${ws.value.id}`, { status: "archived" });
  await store.refresh();
  router.push("/");
}

async function toggle(c: Check) {
  await api.patch(`/api/workspaces/${ws.value!.id}/launch-checklist/${c.id}`, { done: !c.done });
  c.done = !c.done;
}
async function copy(label: string, text: string) {
  try { await navigator.clipboard.writeText(text); copied.value = label; setTimeout(() => (copied.value = ""), 1500); } catch { /* clipboard blocked */ }
}

onMounted(async () => {
  const id = Number(route.query.ws);
  if (!id) return;
  try {
    ws.value = await api.get<Workspace>(`/api/workspaces/${id}`);
    const seeds = (await api.get<Record<string, unknown>>(`/api/workspaces/${id}/settings`)).seed_topics as string[] | undefined;
    form.value = { topics: (seeds || []).join(", "), market_country: ws.value.market_country, language: ws.value.language, content_strategy: ws.value.content_strategy };
    try {
      await loadResults();
      if (ws.value.status === "active") step.value = 3; else step.value = 2;
    } catch { step.value = 1; }
  } catch (e) { err.value = (e as Error).message; }
});
</script>

<template>
  <div class="row" style="justify-content: space-between; align-items: flex-start">
    <div>
      <h1>Kênh mới</h1>
      <p class="sub">Nghiên cứu thị trường trước, chọn tên, mô tả và tag dựa trên số liệu, rồi mới tạo kênh.</p>
    </div>
    <button v-if="ws && ws.status === 'draft'" class="mini" @click="discard">Bỏ nháp</button>
  </div>
  <ol class="steps">
    <li :class="{ on: step === 1, done: step > 1 }">1 · Nghiên cứu</li>
    <li :class="{ on: step === 2, done: step > 2 }">2 · Chọn tên, mô tả, tag</li>
    <li :class="{ on: step === 3 }">3 · Tạo kênh và tài khoản</li>
  </ol>
  <div v-if="err" class="error">{{ err }}</div>

  <!-- 1 · research -->
  <div v-if="step === 1" class="card">
    <h2 style="margin-top:0">Bạn muốn làm kênh về chủ đề gì?</h2>
    <label>Chủ đề gốc (cách nhau bằng dấu phẩy)<textarea v-model="form.topics" rows="2" placeholder="vd: nhạc chill buồn, lofi việt, nhạc tâm trạng"></textarea></label>
    <div class="grid g3">
      <label>Thị trường<select v-model="form.market_country" @change="onMarket"><option v-for="m in MARKETS" :key="m[0]" :value="m[0]">{{ m[2] }}</option></select></label>
      <label>Ngôn ngữ<select v-model="form.language"><option v-for="l in LANGS" :key="l[0]" :value="l[0]">{{ l[1] }}</option></select></label>
      <label>Loại video<select v-model="form.content_strategy"><option value="long_form">Video dài</option><option value="shorts">Shorts</option><option value="mixed">Cả hai</option></select></label>
    </div>
    <div class="row" style="margin-top:12px">
      <button class="primary" :disabled="busy || !form.topics.trim()" @click="runResearch">{{ busy ? "Đang nghiên cứu…" : "Bắt đầu nghiên cứu" }}</button>
      <span class="muted small">Mất khoảng 1–3 phút. Dùng YouTube API key trong Cài đặt (khoảng 300–600 đơn vị quota).</span>
    </div>
    <ul v-if="tasks.length" class="tasks">
      <li v-for="t in tasks" :key="t.key" :class="t.state">
        <span class="ic">{{ { todo: "○", run: "✱", ok: "✓", fail: "✗" }[t.state] }}</span> {{ t.label }}
        <span v-if="t.note" class="muted small"> · {{ t.note }}</span>
      </li>
    </ul>
  </div>

  <!-- 2 · choose -->
  <template v-if="step === 2 && plan">
    <div class="grid g2">
      <div class="card">
        <h2 style="margin-top:0">Thị trường</h2>
        <dl v-if="brief" class="facts">
          <dt>Mẫu phân tích</dt><dd>{{ brief.corpus.videos }} video từ {{ brief.corpus.channels }} kênh</dd>
          <dt>Mức cạnh tranh</dt><dd>{{ CONC[brief.payload.saturation.concentration] || brief.payload.saturation.concentration }}</dd>
          <dt>Kênh hoạt động 90 ngày</dt><dd>{{ brief.payload.saturation.channels_active_90d }} (mới {{ brief.payload.saturation.new_channels_le_90d }})</dd>
          <dt>Đối thủ đăng/tuần</dt><dd>{{ brief.payload.saturation.median_uploads_per_week ?? "—" }} video (trung vị)</dd>
          <dt>Từ hay gặp ở đối thủ</dt><dd>{{ plan.payload.pillars.map((p) => p.name).join(" · ") || "—" }}</dd>
          <dt>Lịch đăng đề xuất</dt><dd>{{ plan.payload.cadence.long_form_per_week }} video dài + {{ plan.payload.cadence.shorts_per_week }} Shorts / tuần</dd>
        </dl>
      </div>
      <div class="card">
        <h2 style="margin-top:0">Đối thủ chính</h2>
        <table class="mini-t">
          <tr v-for="c in comps" :key="c.id"><td><a :href="c.channel.url" target="_blank">{{ c.channel.title }}</a></td>
            <td class="num">{{ c.channel.subscribers != null ? num(c.channel.subscribers) : "ẩn" }}</td>
            <td class="num muted">{{ c.channel.age_days != null ? Math.round(c.channel.age_days / 30) + " th" : "" }}</td></tr>
        </table>
        <p v-if="!comps.length" class="muted">Chưa tìm thấy đối thủ trực tiếp. Thử chủ đề cụ thể hơn.</p>
      </div>
    </div>

    <div class="card">
      <h2 style="margin-top:0">Tên kênh</h2>
      <div v-for="n in plan.payload.name_candidates" :key="n.name" class="cand">
        <label class="inline"><input type="radio" v-model="pick.name" :value="n.name" /> <b>{{ n.name }}</b></label>
        <span class="pill" :class="STATUS[n.status]?.[1]">{{ STATUS[n.status]?.[0] || n.status }}</span>
        <span class="muted small">{{ n.rationale }}</span>
        <a class="small" :href="ytSearch(n.name)" target="_blank">Kiểm tra trên YouTube</a>
      </div>
      <div class="cand">
        <label class="inline"><input type="radio" v-model="pick.name" value="__custom" /> Tự đặt:</label>
        <input v-model="pick.custom" placeholder="tên kênh của bạn" @focus="pick.name = '__custom'" style="max-width: 320px" />
        <a v-if="pick.custom" class="small" :href="ytSearch(pick.custom)" target="_blank">Kiểm tra trên YouTube</a>
      </div>
      <label>Mô tả kênh <span class="muted small">({{ pick.description.length }}/{{ plan.payload.description.limit }})</span>
        <textarea v-model="pick.description" rows="6" :maxlength="plan.payload.description.limit"></textarea></label>
      <label>Tag / từ khoá kênh (cách nhau bằng dấu phẩy)<textarea v-model="pick.keywords" rows="2"></textarea></label>
      <div class="row" style="margin-top:12px">
        <button class="primary" :disabled="busy || !finalName" @click="createChannel">Tạo kênh “{{ finalName || "…" }}”</button>
        <button class="mini" :disabled="busy" @click="step = 1">Nghiên cứu lại</button>
      </div>
    </div>
  </template>

  <!-- 3 · created -->
  <template v-if="step === 3 && ws && plan">
    <div class="card okcard">
      <h2 style="margin:0">✓ Đã tạo kênh “{{ ws.name }}” trong app</h2>
      <p class="muted small" style="margin:6px 0 0">Kênh có dữ liệu riêng: đối thủ, từ khoá, kế hoạch 30 ý tưởng, video. Bây giờ tạo tài khoản và kênh thật trên YouTube theo danh sách dưới.</p>
      <div class="row" style="margin-top:10px; flex-wrap: wrap; gap: 8px">
        <button class="mini" @click="copy('Tên', ws.name)">{{ copied === "Tên" ? "✓ Đã chép" : "Chép tên" }}</button>
        <button class="mini" @click="copy('Mô tả', plan.effective.description)">{{ copied === "Mô tả" ? "✓ Đã chép" : "Chép mô tả" }}</button>
        <button class="mini" @click="copy('Tag', plan.effective.channel_keywords.join(', '))">{{ copied === "Tag" ? "✓ Đã chép" : "Chép tag" }}</button>
        <router-link :to="`/workspaces/${ws.id}`" class="btnlink">Mở trang kênh (đăng nhập Google) →</router-link>
      </div>
    </div>
    <div class="grid g2 top">
      <div class="card">
        <h2 style="margin-top:0">Việc cần làm trên Google/YouTube</h2>
        <div v-for="c in plan.checklist" :key="c.id" class="chk" :class="{ done: c.done }">
          <input type="checkbox" :checked="c.done" @change="toggle(c)" />
          <div><b>{{ c.title }}</b> <a v-if="c.link" :href="c.link" target="_blank" class="small">mở</a>
            <div class="muted small">{{ c.instructions }}</div></div>
        </div>
      </div>
      <AccountProfile :ws-id="ws.id" />
    </div>
  </template>
</template>

<style scoped>
.steps { display: flex; gap: 8px; list-style: none; padding: 0; margin: 0 0 16px; }
.steps li { padding: 6px 12px; border-radius: 99px; background: var(--surface-2); color: var(--muted); font-size: 13px; }
.steps li.on { background: var(--text, #1d1c1a); color: #fff; font-weight: 600; }
.steps li.done { color: var(--ok); }
.g3 { grid-template-columns: repeat(3, 1fr); gap: 0 14px; }
.g2 { grid-template-columns: 1fr 1fr; gap: 14px; margin-bottom: 14px; }
.top { align-items: start; margin-top: 14px; }
.tasks { list-style: none; padding: 0; margin: 14px 0 0; display: flex; flex-direction: column; gap: 6px; }
.tasks .ic { display: inline-block; width: 18px; }
.tasks .ok .ic { color: var(--ok); } .tasks .fail { color: var(--bad); } .tasks .run .ic { color: var(--accent); }
.facts { display: grid; grid-template-columns: 170px 1fr; gap: 6px 10px; margin: 0; font-size: 14px; }
.facts dt { color: var(--muted); }
.facts dd { margin: 0; }
.mini-t { width: 100%; font-size: 13.5px; border-collapse: collapse; }
.mini-t td { padding: 5px 4px; border-bottom: 1px solid var(--line); }
.num { text-align: right; white-space: nowrap; }
.cand { display: flex; gap: 10px; align-items: center; padding: 6px 0; border-bottom: 1px solid var(--line); flex-wrap: wrap; }
.inline { display: flex; gap: 6px; align-items: center; margin: 0; }
.inline input { width: auto; }
.chk { display: flex; gap: 10px; padding: 8px 0; border-bottom: 1px solid var(--line); }
.chk input { width: auto; margin-top: 3px; }
.chk.done b { text-decoration: line-through; opacity: .6; }
.okcard { border-color: var(--ok); }
.btnlink { margin-left: auto; font-weight: 600; }
.mini { padding: 4px 10px; font-size: 12px; }
</style>
