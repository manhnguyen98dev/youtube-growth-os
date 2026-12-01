<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { API_BASE, api } from "../api";
import { fmtTime } from "../format";
import WorkspacePicker from "../components/WorkspacePicker.vue";
import { researchState } from "../research";

interface Stage { key: string; label: string; mode: string; status: string; provider: string | null; detail: Record<string, any>; error: string | null; deps: string[]; finished_at: string | null }
interface Task { id: number; stage_key: string; title: string; tool: string | null; instructions: string; prompts: Record<string, string>[]; expected: Record<string, any>; status: string; resolution_note: string | null; resolved_by: string | null; created_at: string }
interface Asset { id: number; kind: string; filename: string; rel_path: string; sha256: string; size_bytes: number; duration_seconds: number | null; width: number | null; height: number | null; origin: string; license: string | null; ai_generated: boolean; provenance: Record<string, any>; position: number; active: boolean; created_at: string }
interface Check { key: string; label: string; status: string; detail: string }
interface Qa { id: number; passed: boolean; checks: Check[]; render_asset_id: number | null; script_revision: number | null; created_at: string }
interface Section { key: string; label: string; target_words: number; text: string }
interface Summary { id: number; idea_id: number | null; title: string; format: string; status: string; planned_publish_date: string | null; package_id: number | null; progress: { done: number; total: number; waiting: string[]; failed: string[] }; updated_at: string }
interface Project extends Summary {
  language: string; brief: Record<string, any>; sources: { url: string; title: string | null; note: string | null; added_by: string; added_at: string }[];
  outline: { key: string; label: string; guide: string; target_seconds: number; target_words: number }[];
  script: { revision: number; status: string; sections: Section[]; generated: string };
  shotlist: { section: string; label: string; visual_prompt: string; aspect_ratio: string }[];
  seo: { generated: Record<string, any> | null; user: Record<string, any> | null; effective: { title: string; description: string; tags: string[]; hashtags: string[]; chapters: { t: number; label: string }[]; chapter_timing: string } | null };
  confirmations: Record<string, { by: string; at: string }>; options: Record<string, any>;
  stages: Stage[]; tasks: Task[]; assets: Asset[]; qa: Record<string, Qa | null>; inbox_path: string;
  package: { id: number; state: string; version_number: number | null; content_hash: string | null; target_channel_id: string | null } | null;
  tools: { ffmpeg: boolean; ffprobe: boolean; espeak: boolean };
  integrations: { elevenlabs: boolean; pexels: boolean; nasa: boolean; voice: { voice_id: string | null; voice_name: string | null; model_id: string | null } };
}

const route = useRoute(); const router = useRouter();
const wsId = computed(() => researchState.workspaceId);
const list = ref<Summary[]>([]);
const p = ref<Project | null>(null);
const tab = ref<"tasks" | "script" | "assets" | "video" | "seo" | "qa">("tasks");
const err = ref(""); const info = ref(""); const busy = ref("");
const draft = ref<Section[]>([]);
const src = ref({ url: "", title: "" });
const seo = ref({ title: "", description: "", tags: "" });

async function loadList() {
  if (!wsId.value) return;
  list.value = await api.get<Summary[]>(`/api/workspaces/${wsId.value}/production`);
}
function setProject(x: Project) {
  p.value = x;
  draft.value = x.script?.sections?.map((s) => ({ ...s })) ?? [];
  const e = x.seo?.effective;
  seo.value = { title: e?.title ?? "", description: e?.description ?? "", tags: (e?.tags ?? []).join(", ") };
}
async function open(id: number) {
  try { setProject(await api.get<Project>(`/api/workspaces/${wsId.value}/production/${id}`)); router.replace({ query: { project: String(id) } }); }
  catch (e) { err.value = (e as Error).message; }
}
watch(wsId, async () => {
  p.value = null; err.value = "";
  try {
    await loadList();
    const q = Number(route.query.project);
    if (q && list.value.some((x) => x.id === q)) await open(q);
    else if (list.value.length) await open(list.value[0].id);
  } catch (e) { err.value = (e as Error).message; }
}, { immediate: true });

watch(() => route.query.project, (q) => { const id = Number(q); if (id && wsId.value && id !== p.value?.id && list.value.some((x) => x.id === id)) open(id); });

async function act(label: string, fn: () => Promise<Project | void>, ok?: string) {
  busy.value = label; err.value = ""; info.value = "";
  try { const r = await fn(); if (r) setProject(r); if (ok) info.value = ok; await loadList(); }
  catch (e) { err.value = (e as Error).message; } finally { busy.value = ""; }
}
const base = computed(() => `/api/workspaces/${wsId.value}/production/${p.value?.id}`);
const advance = () => act("adv", () => api.post<Project>(`${base.value}/advance`), "Đã chạy lại các bước tự động.");
const saveScript = (ready: boolean) => act(ready ? "ready" : "save", () => api.put<Project>(`${base.value}/script`, { sections: draft.value.map((s) => ({ key: s.key, text: s.text })), ready }),
  ready ? "Kịch bản đã sẵn sàng. App đã chạy các bước tiếp theo." : "Đã lưu bản nháp.");
const addSource = () => act("src", async () => { const r = await api.post<Project>(`${base.value}/sources`, { url: src.value.url, title: src.value.title || null }); src.value = { url: "", title: "" }; return r; });
const delSource = (i: number) => act("src", () => api.del<Project>(`${base.value}/sources/${i}`));
const checkTask = (t: Task) => act(`t${t.id}`, () => api.post<Project>(`/api/workspaces/${wsId.value}/production-tasks/${t.id}/check`));
const skipTask = (t: Task) => act(`t${t.id}`, () => api.post<Project>(`/api/workspaces/${wsId.value}/production-tasks/${t.id}/skip`, { note: "Bỏ qua theo lựa chọn của người dùng" }));
const scan = () => act("scan", async () => {
  const r = await api.post<{ imported: unknown[]; skipped: { file: string; reason: string }[]; project: Project }>(`${base.value}/inbox/scan`);
  info.value = `Nhập ${r.imported.length} file từ thư mục inbox` + (r.skipped.length ? `, bỏ qua ${r.skipped.length} (${r.skipped.map((s) => s.file).join(", ")})` : "") + ".";
  return r.project;
});
const cards = () => act("cards", () => api.post<Project>(`${base.value}/visuals/local-cards`), "Đã tạo thẻ chữ tạm cho các phần còn thiếu hình.");
const confirm = (key: string) => act(`c${key}`, () => api.post<Project>(`${base.value}/confirm`, { key }));
const setOpt = (o: Record<string, unknown>) => act("opt", () => api.patch<Project>(`${base.value}/options`, o));
const saveSeo = () => act("seo", () => api.patch<Project>(`${base.value}/seo`, { title: seo.value.title, description: seo.value.description, tags: seo.value.tags.split(",").map((t) => t.trim()).filter(Boolean) }), "Đã lưu SEO.");
const patchAsset = (a: Asset, body: Record<string, unknown>) => act(`a${a.id}`, () => api.patch<Project>(`/api/workspaces/${wsId.value}/production-assets/${a.id}`, body));
async function onUpload(slot: string, e: Event) {
  const files = (e.target as HTMLInputElement).files; if (!files?.length) return;
  const lic = slot === "music" ? window.prompt("Giấy phép của bản nhạc (vd. YouTube Audio Library, Epidemic Sound #…)") ?? "" : "";
  for (const f of Array.from(files)) {
    const fd = new FormData(); fd.append("file", f); fd.append("slot", slot); if (lic) fd.append("license", lic);
    await act(`up${slot}`, async () => (await api.upload<{ project: Project }>(`${base.value}/assets`, fd)).project, `Đã tải lên ${f.name}.`);
  }
  (e.target as HTMLInputElement).value = "";
}
interface StockItem { provider: string; id: string; kind: string; title: string; thumb_url: string | null; source_url: string; author: string | null; license: string; width: number | null; height: number | null; duration: number | null; warnings: string[]; already_used: boolean }
const stockOpen = ref(false);
const stk = ref({ provider: "nasa", q: "", kind: "image", section: "", items: [] as StockItem[], note: "" as string | null, page: 1 });
const sectionsWithVisual = computed(() => new Set(active(["image", "video_clip"]).map((a) => a.provenance.section_key)));
function openStock() {
  stockOpen.value = true;
  const missing = p.value?.script?.sections?.find((x) => !sectionsWithVisual.value.has(x.key));
  stk.value.section = missing?.key ?? p.value?.script?.sections?.[0]?.key ?? "";
}
const searchStock = (page = 1) => act("stk", async () => {
  const r = await api.get<{ items: StockItem[]; note: string | null }>(`${base.value}/stock/search?provider=${stk.value.provider}&kind=${stk.value.kind}&page=${page}&q=${encodeURIComponent(stk.value.q)}`);
  stk.value.items = r.items; stk.value.note = r.note; stk.value.page = page;
});
const useStock = (it: StockItem) => act(`imp${it.id}`, async () => {
  const r = await api.post<{ project: Project }>(`${base.value}/stock/import`, { provider: it.provider, id: it.id, kind: it.kind, section_key: stk.value.section || null });
  it.already_used = true;
  const label = r.project.script.sections.find((x) => x.key === stk.value.section)?.label;
  info.value = `Đã thêm “${it.title}” cho phần ${label ?? ""}.`;
  const next = r.project.script.sections.find((x) => !r.project.assets.some((a) => a.active && ["image", "video_clip"].includes(a.kind) && a.provenance.section_key === x.key));
  if (next) stk.value.section = next.key;
  return r.project;
});
const copy = async (t: string) => { try { await navigator.clipboard.writeText(t); info.value = "Đã sao chép."; } catch { /* blocked */ } };

const fileUrl = (a: Asset) => `${API_BASE}/api/workspaces/${wsId.value}/production-assets/${a.id}/file?v=${a.sha256.slice(0, 8)}`;
const openTasks = computed(() => p.value?.tasks.filter((t) => t.status === "open") ?? []);
const active = (k: string | string[]) => p.value?.assets.filter((a) => a.active && (Array.isArray(k) ? k.includes(a.kind) : a.kind === k)) ?? [];
const render = computed(() => active("render")[0]);
const thumb = computed(() => active("thumbnail")[0]);
const voice = computed(() => active("voiceover")[0]);
const words = (t: string) => t.trim() ? t.trim().split(/\s+/).length : 0;
const hasPh = (t: string) => /\[(VIẾT|WRITE)[^\]]*\]/.test(t);
const SST: Record<string, [string, string]> = { pending: ["chờ", ""], waiting_for_manual_action: ["cần bạn", "warn"], done: ["xong", "ok"], skipped: ["bỏ qua", ""], failed: ["lỗi", "bad"] };
const PST: Record<string, [string, string]> = { in_production: ["Đang sản xuất", ""], waiting_manual: ["Chờ bạn làm", "warn"], qa_failed: ["QA chưa đạt", "bad"], ready_for_approval: ["Sẵn sàng gửi duyệt", "ok"], submitted: ["Đã vào hàng chờ duyệt", "ok"], cancelled: ["Đã huỷ", ""] };
const ORIGIN: Record<string, string> = { generated_local: "tạo trên máy", imported_manual: "bạn nhập", ai_tool_manual: "công cụ AI (bạn nhập)", user_recorded: "bạn thu", local_tts: "giọng máy cục bộ", ai_tts: "ElevenLabs", stock_library: "thư viện ảnh" };
const KIND: Record<string, string> = { voiceover: "Giọng đọc", image: "Hình", video_clip: "Clip", music: "Nhạc", sfx: "Hiệu ứng", render: "Video dựng", subtitle: "Phụ đề", thumbnail: "Thumbnail" };
const QAK: Record<string, string> = { qa_technical: "QA kỹ thuật", qa_editorial: "QA nội dung", qa_rights: "QA bản quyền & chính sách" };
const CST: Record<string, string> = { pass: "ok", warn: "warn", fail: "bad", pending: "" };
const CSTL: Record<string, string> = { pass: "đạt", warn: "lưu ý", fail: "không đạt", pending: "chờ bạn" };
const mb = (b: number) => b > 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.round(b / 1e3)} KB`;
const ts = (t: number) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
</script>

<template>
  <h1>Production Studio</h1>
  <p class="sub">Sản xuất từng video qua 16 bước có trạng thái rõ ràng. Bước nào cần công cụ chưa kết nối sẽ thành việc cho bạn, kèm prompt và thư mục thả file. Không bước nào được đánh dấu xong khi chưa có file thật.</p>
  <WorkspacePicker />
  <div v-if="err" class="error">{{ err }}</div>
  <div v-if="info" class="info">{{ info }}</div>

  <div v-if="!list.length" class="card muted">Chưa có dự án sản xuất. Vào Content Planner và bấm “Bắt đầu sản xuất” cho một ý tưởng.</div>

  <div v-else class="layout">
    <div class="card plist">
      <div v-for="x in list" :key="x.id" class="pi" :class="{ sel: p?.id === x.id }" @click="open(x.id)">
        <b>{{ x.title }}</b>
        <div class="tiny muted">{{ x.format === "short_candidate" ? "Shorts" : "Video dài" }}<template v-if="x.planned_publish_date"> · đăng {{ x.planned_publish_date }}</template></div>
        <div class="row" style="gap:6px;margin-top:4px"><span :class="['pill', PST[x.status]?.[1]]">{{ PST[x.status]?.[0] ?? x.status }}</span><span class="tiny muted">{{ x.progress.done }}/{{ x.progress.total }}</span></div>
      </div>
    </div>

    <div v-if="p" class="main">
      <div class="card head">
        <div class="row" style="justify-content:space-between">
          <div><h2 style="margin:0">{{ p.title }}</h2>
            <div class="tiny muted">{{ p.format === "short_candidate" ? "Shorts 9:16" : "Video dài 16:9" }} · kịch bản bản {{ p.script?.revision ?? "—" }} · cập nhật {{ fmtTime(p.updated_at) }}</div></div>
          <div class="row">
            <span :class="['pill', PST[p.status]?.[1]]">{{ PST[p.status]?.[0] ?? p.status }}</span>
            <button :disabled="!!busy || p.status === 'cancelled'" @click="advance">{{ busy === "adv" ? "Đang chạy…" : "Chạy các bước tự động" }}</button>
          </div>
        </div>
        <div class="pipe">
          <div v-for="(s, i) in p.stages" :key="s.key" :class="['stg', s.status]" :title="(s.error ?? '') + (s.detail?.reset_reason ? ` (đặt lại: ${s.detail.reset_reason})` : '')">
            <span class="n">{{ i + 1 }}</span><span class="l">{{ s.label }}</span><span :class="['pill', SST[s.status][1]]">{{ SST[s.status][0] }}</span>
            <span v-if="s.mode !== 'auto'" class="tiny muted md">{{ s.mode === "manual" ? "thủ công" : "kết hợp" }}</span>
          </div>
        </div>
        <div v-if="p.package" class="pk small">Gói video #{{ p.package.id }} · phiên bản {{ p.package.version_number }} · <b>{{ p.package.state === "awaiting_approval" ? "đang chờ bạn duyệt" : p.package.state }}</b> · kênh đích {{ p.package.target_channel_id }} ·
          <router-link to="/approvals">Mở hàng chờ duyệt</router-link> <span class="muted">(app không tự đăng; upload thật ở Milestone 6)</span></div>
      </div>

      <div class="row tabs">
        <button :class="{ on: tab === 'tasks' }" @click="tab = 'tasks'">Việc của bạn <span class="muted">{{ openTasks.length }}</span></button>
        <button :class="{ on: tab === 'script' }" @click="tab = 'script'">Nguồn & kịch bản</button>
        <button :class="{ on: tab === 'assets' }" @click="tab = 'assets'">Tài nguyên <span class="muted">{{ p.assets.filter((a) => a.active).length }}</span></button>
        <button :class="{ on: tab === 'video' }" @click="tab = 'video'">Video & thumbnail</button>
        <button :class="{ on: tab === 'seo' }" @click="tab = 'seo'">SEO</button>
        <button :class="{ on: tab === 'qa' }" @click="tab = 'qa'">QA</button>
      </div>

      <!-- TASKS -->
      <template v-if="tab === 'tasks'">
        <div v-if="!openTasks.length" class="card muted">Không có việc nào đang chờ bạn.</div>
        <div v-for="t in openTasks" :key="t.id" class="card task">
          <div class="row" style="justify-content:space-between"><h2 style="margin:0">{{ t.title }}</h2><span v-if="t.tool" class="pill">{{ t.tool }}</span></div>
          <p class="small">{{ t.instructions }}</p>
          <template v-if="t.stage_key === 'research'">
            <div class="row"><input v-model="src.url" placeholder="https://… (bài báo, trang chính thức)" style="flex:1" /><input v-model="src.title" placeholder="Tên nguồn" style="width:180px" />
              <button class="primary" :disabled="!src.url || !!busy" @click="addSource">Thêm nguồn</button></div>
          </template>
          <template v-if="t.stage_key === 'script'"><button class="primary" @click="tab = 'script'">Mở trình viết kịch bản</button></template>
          <div v-if="t.prompts.length" class="prompts">
            <div v-for="(pr, i) in t.prompts" :key="i" class="pr">
              <span class="pill">{{ pr.section }}</span>
              <div class="small">{{ pr.prompt ?? pr.text }}</div>
              <button class="mini" @click="copy(pr.prompt ?? pr.text)">Sao chép</button>
            </div>
          </div>
          <div v-if="t.expected.drop_folder" class="drop tiny">Thả file vào: <span class="mono">{{ p.inbox_path }}/{{ t.expected.drop_folder.replace("inbox/", "") }}</span> (app tự quét mỗi phút) <template v-if="t.stage_key === 'visuals'">· đặt tên s1_, s2_… để khớp từng phần kịch bản</template></div>
          <div class="row" style="margin-top:8px">
            <label v-if="t.stage_key === 'voiceover' || t.stage_key === 'visuals' || t.stage_key === 'music'" class="up">
              <input type="file" :multiple="t.stage_key === 'visuals'" :accept="t.stage_key === 'visuals' ? 'image/*,video/*' : 'audio/*'" @change="onUpload(t.stage_key, $event)" hidden />
              <span class="btn">{{ busy.startsWith("up") ? "Đang tải…" : "Tải file lên" }}</span></label>
            <button v-if="t.expected.drop_folder" :disabled="!!busy" @click="scan">Quét thư mục inbox</button>
            <button v-if="t.stage_key === 'visuals'" class="primary" :disabled="!!busy" @click="openStock">Tìm ảnh thật (NASA / Pexels)</button>
            <button v-if="t.stage_key === 'visuals'" :disabled="!!busy" @click="cards">{{ busy === "cards" ? "Đang tạo…" : "Tạo thẻ chữ tạm (bản nháp)" }}</button>
            <button v-if="t.expected.kind === 'confirmation'" class="primary" :disabled="!!busy" @click="confirm(t.expected.key)">Tôi xác nhận</button>
            <button v-if="t.expected.optional" :disabled="!!busy" @click="skipTask(t)">Bỏ qua bước này</button>
            <button v-if="t.expected.kind !== 'confirmation'" :disabled="!!busy" @click="checkTask(t)">Kiểm tra lại</button>
          </div>
          <div v-if="t.expected.min_count" class="tiny muted">Cần ít nhất {{ t.expected.min_count }} {{ t.expected.kind === "sources" ? "nguồn" : "file" }}.</div>
        </div>
      </template>

      <div v-if="stockOpen && (tab === 'tasks' || tab === 'assets')" class="card stock">
        <div class="row" style="justify-content:space-between"><h2 style="margin:0">Ảnh / video thật</h2><button class="mini" @click="stockOpen = false">Đóng</button></div>
        <div class="row" style="margin-top:8px">
          <button :class="{ on: stk.provider === 'nasa' }" @click="stk.provider = 'nasa'; stk.kind = 'image'">Thư viện NASA</button>
          <button :class="{ on: stk.provider === 'pexels' }" :disabled="!p.integrations.pexels" :title="p.integrations.pexels ? '' : 'Thêm Pexels API key trong Cài đặt'" @click="stk.provider = 'pexels'">Pexels{{ p.integrations.pexels ? "" : " (cần key)" }}</button>
          <select v-if="stk.provider === 'pexels'" v-model="stk.kind" style="width:auto"><option value="image">Ảnh</option><option value="video">Video</option></select>
          <input v-model="stk.q" placeholder="Từ khoá, vd. black hole" style="flex:1;min-width:180px" @keyup.enter="searchStock(1)" />
          <button class="primary" :disabled="!stk.q || !!busy" @click="searchStock(1)">{{ busy === "stk" ? "Đang tìm…" : "Tìm" }}</button>
        </div>
        <div class="row" style="margin-top:8px"><span class="small muted">Dùng cho phần:</span>
          <select v-model="stk.section" style="width:auto">
            <option v-for="x in p.script?.sections ?? []" :key="x.key" :value="x.key">{{ x.label }}{{ sectionsWithVisual.has(x.key) ? " ✓" : "" }}</option>
          </select>
          <span v-if="stk.note" class="tiny muted">{{ stk.note }}</span>
        </div>
        <div class="sgrid">
          <div v-for="it in stk.items" :key="it.provider + it.id" class="si" :class="{ used: it.already_used }">
            <img v-if="it.thumb_url" :src="it.thumb_url" loading="lazy" />
            <div class="tiny"><b>{{ it.title }}</b></div>
            <div class="tiny muted">{{ it.author }}<template v-if="it.width"> · {{ it.width }}×{{ it.height }}</template><template v-if="it.duration"> · {{ it.duration }}s</template> · <a :href="it.source_url" target="_blank">nguồn</a></div>
            <div v-for="w in it.warnings" :key="w" class="tiny badT">⚠ {{ w }}</div>
            <button class="mini" :disabled="!!busy || it.already_used" @click="useStock(it)">{{ it.already_used ? "Đã dùng" : busy === `imp${it.id}` ? "Đang tải…" : "Dùng ảnh này" }}</button>
          </div>
        </div>
        <div v-if="stk.items.length" class="row" style="justify-content:center;margin-top:8px">
          <button class="mini" :disabled="stk.page <= 1 || !!busy" @click="searchStock(stk.page - 1)">‹ Trước</button><span class="tiny muted">trang {{ stk.page }}</span>
          <button class="mini" :disabled="!!busy" @click="searchStock(stk.page + 1)">Sau ›</button></div>
        <div class="tiny muted" style="margin-top:6px">Giấy phép và tác giả được lưu cùng từng file và tự ghi vào phần mô tả video.</div>
      </div>

      <!-- SCRIPT -->
      <template v-if="tab === 'script'">
        <div class="card">
          <h2>Nguồn tham khảo <span class="tiny muted">(video đối thủ không phải nguồn)</span></h2>
          <div v-for="(s, i) in p.sources" :key="s.url" class="srcrow small"><a :href="s.url" target="_blank">{{ s.title ?? s.url }}</a> <span class="tiny muted">{{ s.url }}</span>
            <button class="mini" :disabled="!!busy" @click="delSource(i)">Xoá</button></div>
          <div class="row" style="margin-top:6px"><input v-model="src.url" placeholder="https://…" style="flex:1" /><input v-model="src.title" placeholder="Tên nguồn" style="width:180px" />
            <button :disabled="!src.url || !!busy" @click="addSource">Thêm</button></div>
          <div v-if="p.brief?.competitor_refs?.length" class="tiny muted" style="margin-top:8px">Mô thức tham khảo (chỉ học cấu trúc): {{ p.brief.competitor_refs.map((r: any) => r.title).join(" · ") }}</div>
        </div>
        <div class="card" v-if="draft.length">
          <div class="row" style="justify-content:space-between"><h2 style="margin:0">Kịch bản · bản {{ p.script.revision }}</h2>
            <span :class="['pill', p.script.status === 'ready' ? 'ok' : 'warn']">{{ p.script.status === "ready" ? "Sẵn sàng" : "Bản nháp" }}</span></div>
          <div class="tiny muted">Chưa có khoá AI: khung dưới đây dựng theo mẫu của kênh. Viết lời của bạn vào từng phần, thay hết chỗ [VIẾT: …].</div>
          <div v-for="s in draft" :key="s.key" class="sec">
            <div class="row" style="justify-content:space-between"><b>{{ s.label }}</b>
              <span class="tiny" :class="hasPh(s.text) ? 'badT' : 'muted'">{{ words(s.text) }} / ~{{ s.target_words }} chữ<template v-if="hasPh(s.text)"> · còn chỗ trống</template></span></div>
            <div class="tiny muted">{{ p.outline.find((o) => o.key === s.key)?.guide }} · ~{{ p.outline.find((o) => o.key === s.key)?.target_seconds }}s</div>
            <textarea v-model="s.text" :rows="Math.max(2, Math.ceil(s.target_words / 18))"></textarea>
          </div>
          <div class="row" style="justify-content:flex-end">
            <button :disabled="!!busy" @click="saveScript(false)">Lưu nháp</button>
            <button class="primary" :disabled="!!busy || draft.some((s) => hasPh(s.text) || !s.text.trim())" @click="saveScript(true)">{{ busy === "ready" ? "Đang xử lý…" : "Kịch bản sẵn sàng" }}</button>
          </div>
        </div>
        <div class="card" v-if="p.shotlist.length">
          <h2>Shot list</h2>
          <div v-for="s in p.shotlist" :key="s.section" class="pr"><span class="pill">{{ s.label }}</span><div class="small">{{ s.visual_prompt }}</div><button class="mini" @click="copy(s.visual_prompt)">Sao chép</button></div>
        </div>
      </template>

      <!-- ASSETS -->
      <template v-if="tab === 'assets'">
        <div class="card row">
          <span class="small muted">Thư mục thả file:</span><span class="mono tiny">{{ p.inbox_path }}</span>
          <button :disabled="!!busy" @click="scan">Quét inbox</button>
          <button class="primary" :disabled="!!busy || !p.shotlist.length" @click="openStock">Tìm ảnh thật</button>
          <label class="up"><input type="file" multiple accept="image/*,video/*" @change="onUpload('visuals', $event)" hidden /><span class="btn">+ Hình/clip</span></label>
          <label class="up"><input type="file" accept="audio/*" @change="onUpload('voiceover', $event)" hidden /><span class="btn">+ Giọng đọc</span></label>
          <label class="up"><input type="file" accept="audio/*" @change="onUpload('music', $event)" hidden /><span class="btn">+ Nhạc</span></label>
          <label class="up"><input type="file" accept="image/*" @change="onUpload('thumbnail', $event)" hidden /><span class="btn">+ Thumbnail</span></label>
        </div>
        <div class="card tablecard">
          <table>
            <thead><tr><th></th><th>File</th><th>Loại · nguồn gốc</th><th>Kỹ thuật</th><th>Giấy phép</th><th></th></tr></thead>
            <tbody>
              <tr v-for="a in p.assets" :key="a.id" :class="{ off: !a.active }">
                <td><img v-if="a.kind === 'image' || a.kind === 'thumbnail'" :src="fileUrl(a)" class="th" /></td>
                <td class="small"><b>{{ a.provenance.original_filename ?? a.filename }}</b><div class="tiny muted mono">sha256 {{ a.sha256.slice(0, 12) }}…</div>
                  <div v-if="a.provenance.section_key" class="tiny muted">phần: {{ a.provenance.section_key }}</div>
                  <div v-if="a.provenance.stock" class="tiny muted">{{ a.provenance.stock.author }} · <a :href="a.provenance.stock.source_url" target="_blank">{{ a.provenance.stock.provider }}</a></div></td>
                <td class="small">{{ KIND[a.kind] ?? a.kind }}<div class="tiny muted">{{ ORIGIN[a.origin] ?? a.origin }}<template v-if="a.ai_generated"> · <b>AI/tổng hợp</b></template><template v-if="a.provenance.placeholder"> · bản tạm</template></div></td>
                <td class="tiny muted">{{ a.width ? `${a.width}×${a.height}` : "" }} {{ a.duration_seconds ? `${a.duration_seconds.toFixed(1)}s` : "" }} · {{ mb(a.size_bytes) }}</td>
                <td><input :value="a.license ?? ''" placeholder="chưa ghi" class="lic" @change="patchAsset(a, { license: ($event.target as HTMLInputElement).value })" /></td>
                <td class="nowrap"><label class="tiny"><input type="checkbox" :checked="a.ai_generated" @change="patchAsset(a, { ai_generated: ($event.target as HTMLInputElement).checked })" class="cb" /> AI</label>
                  <button v-if="!['render', 'subtitle'].includes(a.kind)" class="mini" @click="patchAsset(a, { active: !a.active })">{{ a.active ? "Bỏ dùng" : "Dùng lại" }}</button></td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>

      <!-- VIDEO -->
      <div v-if="tab === 'video'" class="grid vid">
        <div class="card">
          <h2>Video dựng <span v-if="render" class="tiny muted">render {{ p.stages.find((s) => s.key === 'assembly')?.detail.render_version }}</span></h2>
          <video v-if="render" :src="fileUrl(render)" controls :class="p.format === 'short_candidate' ? 'v916' : 'v169'"></video>
          <div v-else class="muted small">Chưa dựng: cần kịch bản, giọng đọc, hình ảnh và nhạc (hoặc bỏ qua nhạc).</div>
          <div v-if="render" class="tiny muted">{{ render.width }}×{{ render.height }} · {{ render.duration_seconds?.toFixed(1) }}s · {{ mb(render.size_bytes) }} · FFmpeg trên máy bạn</div>
          <label class="tiny cbl"><input type="checkbox" class="cb" :checked="!!p.options.burn_captions" @change="setOpt({ burn_captions: ($event.target as HTMLInputElement).checked })" /> Gắn cứng phụ đề vào video</label>
        </div>
        <div class="card">
          <h2>Thumbnail</h2>
          <img v-if="thumb" :src="fileUrl(thumb)" class="tb" />
          <div v-if="thumb" class="tiny muted">{{ thumb.width }}×{{ thumb.height }} · {{ mb(thumb.size_bytes) }} · {{ ORIGIN[thumb.origin] }}</div>
          <label class="up" style="margin-top:8px"><input type="file" accept="image/*" @change="onUpload('thumbnail', $event)" hidden /><span class="btn">Dùng thumbnail của bạn</span></label>
          <h2 style="margin-top:16px">Giọng đọc</h2>
          <audio v-if="voice" :src="fileUrl(voice)" controls style="width:100%"></audio>
          <div v-if="voice" class="tiny muted">{{ ORIGIN[voice.origin] }}<template v-if="voice.origin === 'ai_tts'"> · {{ voice.provenance.voice_name }} · {{ voice.provenance.characters_billed }} ký tự tính phí lần này</template><template v-if="voice.origin === 'local_tts'"> · giọng máy để căn thời gian, nên thay bằng giọng thật trước khi đăng</template></div>
          <div class="row" style="margin-top:6px"><span class="tiny muted">Nguồn giọng:</span>
            <select :value="p.options.voice_provider ?? 'auto'" style="width:auto" @change="setOpt({ voice_provider: ($event.target as HTMLSelectElement).value })">
              <option value="auto">Tự động (ElevenLabs nếu đã chọn giọng, không thì giọng máy)</option><option value="elevenlabs">ElevenLabs</option><option value="espeak">Giọng máy (nháp)</option><option value="manual">Tôi tự thu / nhập</option></select></div>
          <div class="tiny muted" style="margin-top:4px">Giọng ElevenLabs của kênh: <b>{{ p.integrations.voice.voice_name ?? "chưa chọn" }}</b> · <router-link to="/settings">đổi trong Cài đặt</router-link></div>
        </div>
      </div>

      <!-- SEO -->
      <div v-if="tab === 'seo'" class="card">
        <div v-if="!p.seo?.effective" class="muted small">SEO được dựng sau khi có giọng đọc và nguồn.</div>
        <template v-else>
          <label>Tiêu đề ({{ seo.title.length }}/100)</label><input v-model="seo.title" />
          <label>Mô tả</label><textarea v-model="seo.description" rows="12"></textarea>
          <label>Tags ({{ seo.tags.length }}/500 ký tự)</label><input v-model="seo.tags" />
          <div class="tiny muted" style="margin-top:6px">Chapter: {{ p.seo.effective.chapters.length ? p.seo.effective.chapters.map((c) => `${ts(c.t)} ${c.label}`).join(" · ") : "không (Shorts hoặc quá ngắn)" }} · thời gian {{ p.seo.effective.chapter_timing === "exact" ? "chính xác theo giọng đọc" : "ước tính" }}</div>
          <div class="row" style="justify-content:flex-end;margin-top:8px"><button class="primary" :disabled="!!busy" @click="saveSeo">Lưu SEO</button></div>
        </template>
      </div>

      <!-- QA -->
      <div v-if="tab === 'qa'" class="grid qa">
        <div v-for="k in ['qa_technical', 'qa_editorial', 'qa_rights']" :key="k" class="card">
          <div class="row" style="justify-content:space-between"><h2 style="margin:0">{{ QAK[k] }}</h2>
            <span v-if="p.qa[k]" :class="['pill', p.qa[k]!.passed ? 'ok' : p.qa[k]!.checks.some((c) => c.status === 'fail') ? 'bad' : 'warn']">{{ p.qa[k]!.passed ? "đạt" : p.qa[k]!.checks.some((c) => c.status === "fail") ? "không đạt" : "chờ xác nhận" }}</span></div>
          <div v-if="!p.qa[k]" class="muted small" style="margin-top:8px">Chưa chạy.</div>
          <div v-else>
            <div v-for="c in p.qa[k]!.checks" :key="c.key" class="ck small"><span :class="['pill', CST[c.status]]">{{ CSTL[c.status] }}</span><div><b>{{ c.label }}</b><div class="tiny muted">{{ c.detail }}</div></div></div>
            <div class="tiny muted">Chạy lúc {{ fmtTime(p.qa[k]!.created_at) }}</div>
            <button v-if="k === 'qa_editorial' && p.qa[k]!.checks.some((c) => c.status === 'pending')" class="primary" style="margin-top:8px" :disabled="!!busy" @click="confirm('fact_check')">Tôi đã fact-check kịch bản</button>
            <button v-if="k === 'qa_rights' && p.qa[k]!.checks.some((c) => c.status === 'pending')" class="primary" style="margin-top:8px" :disabled="!!busy" @click="confirm('rights')">Tôi xác nhận bản quyền & nguyên tắc</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.info { background: var(--ok-soft); color: var(--ok); padding: 10px 14px; border-radius: 8px; margin-bottom: 12px; }
.small { font-size: 12.5px; } .tiny { font-size: 11.5px; }
.mini { padding: 2px 8px; font-size: 12px; }
.badT { color: var(--bad); }
.layout { display: grid; grid-template-columns: 250px 1fr; gap: 14px; align-items: start; }
.plist { padding: 6px; position: sticky; top: 16px; }
.pi { padding: 9px; border-radius: 8px; cursor: pointer; }
.pi:hover, .pi.sel { background: var(--surface-2); }
.main { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.pipe { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 6px; margin-top: 12px; }
.stg { display: flex; align-items: center; gap: 6px; border: 1px solid var(--line); border-radius: 8px; padding: 5px 8px; font-size: 12px; position: relative; }
.stg .n { font-weight: 700; color: var(--muted); width: 16px; }
.stg .l { flex: 1; }
.stg.done { border-color: var(--ok); }
.stg.waiting_for_manual_action { border-color: var(--warn); background: var(--warn-soft); }
.stg.failed { border-color: var(--bad); background: var(--bad-soft); }
.stg .md { position: absolute; top: -8px; right: 6px; background: var(--surface); padding: 0 3px; font-size: 10px; }
.pk { margin-top: 10px; background: var(--ok-soft); padding: 8px 10px; border-radius: 8px; }
.tabs { gap: 6px; }
.tabs button { padding: 5px 14px; border-radius: 99px; font-size: 13px; }
.task p { margin: 6px 0 8px; }
.prompts { display: flex; flex-direction: column; gap: 6px; margin-top: 6px; }
.pr { display: grid; grid-template-columns: 80px 1fr auto; gap: 8px; align-items: start; padding: 6px; background: var(--surface-2); border-radius: 6px; margin-top: 6px; }
.drop { margin-top: 8px; background: var(--surface-2); padding: 6px 8px; border-radius: 6px; }
.up { display: inline-block; margin: 0; }
.up .btn { display: inline-block; padding: 6px 12px; border: 1px solid var(--line); border-radius: 8px; cursor: pointer; font-size: 13px; color: var(--text); background: var(--surface); }
.sec { margin-top: 12px; }
.sec textarea, .card textarea { width: 100%; box-sizing: border-box; font-family: inherit; margin-top: 4px; }
.srcrow { padding: 4px 0; border-bottom: 1px dashed var(--line); display: flex; gap: 8px; align-items: center; }
.srcrow button { margin-left: auto; }
.tablecard { padding: 0; overflow: auto; }
.th { width: 64px; height: 40px; object-fit: cover; border-radius: 4px; background: var(--surface-2); }
tr.off { opacity: .45; }
.lic { width: 170px; font-size: 12px; padding: 4px 6px; }
.cb { width: auto; margin: 0 3px 0 0; }
.nowrap { white-space: nowrap; }
.vid { grid-template-columns: 1.2fr 1fr; align-items: start; }
.v916 { width: 100%; max-height: 560px; aspect-ratio: 9/16; background: #000; border-radius: 8px; }
.v169 { width: 100%; aspect-ratio: 16/9; background: #000; border-radius: 8px; }
.tb { width: 100%; aspect-ratio: 16/9; object-fit: cover; border-radius: 8px; }
.cbl { display: flex; align-items: center; margin-top: 8px; color: var(--text); }
.sgrid { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 10px; margin-top: 10px; }
.si { border: 1px solid var(--line); border-radius: 8px; padding: 6px; display: flex; flex-direction: column; gap: 3px; }
.si img { width: 100%; aspect-ratio: 16/10; object-fit: cover; border-radius: 5px; background: var(--surface-2); }
.si.used { opacity: .5; }
.si button { margin-top: auto; }
.qa { grid-template-columns: repeat(3, 1fr); align-items: start; }
.ck { display: flex; gap: 8px; align-items: flex-start; padding: 6px 0; border-bottom: 1px dashed var(--line); }
.ck .pill { min-width: 64px; justify-content: center; }
</style>
