<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from "vue";
import { API_BASE, api } from "../api";
import WorkspacePicker from "../components/WorkspacePicker.vue";
import { researchState } from "../research";

interface Asset { id: number; kind: string; title: string; style: string | null; lyrics: string | null; source_url: string | null; original_name: string; duration_s: number | null; status: string; used_in_playlists: number; rights_confirmed: boolean; rights_confirmed_by: string | null; imported_at: string | null; scene: string | null; image_id: number | null; image_prompt: string | null }
interface Lib { folder: string | null; tracks: Asset[]; images: Asset[]; summary: { active_tracks: number; minutes: number; unconfirmed: number }; presets: { key: string; label: string }[]; scenes: { key: string; label: string }[]; ai_photos: boolean }
interface Chapter { start: number; title: string; track_id: number; scene?: string | null }
interface Short { track_id: number; title: string; start: number; seconds: number; url: string; package_id: number | null }
interface Playlist { id: number; title: string; style: string | null; status: string; progress: number; error: string | null; options: { crossfade_s: number; fps: number; waveform: boolean; show_titles: boolean; visual: string; brand: string | null; thumb_title?: string | null; thumb_sub?: string | null }; background_id: number | null; tracks: Asset[]; track_ids: number[]; planned_duration_s: number; duration_s: number | null; chapters: Chapter[]; render_url: string | null; thumbnail_url: string | null; stale: boolean; seo: { title: string; description: string; tags: string[] }; rights_missing: string[]; shorts: Short[]; package_id: number | null; package_state: string | null; photo_prompt: string }
interface Prompts { style: string; exclude: string; songs: { title: string; lyrics_brief: string; structure: string }[]; steps: string[] }

const wsId = computed(() => researchState.workspaceId);
const tab = ref<"lib" | "suno" | "art" | "pl">("lib");
const lib = ref<Lib | null>(null);
const pls = ref<Playlist[]>([]);
const selPl = ref<number | null>(null);
const pl = computed(() => pls.value.find((p) => p.id === selPl.value) ?? null);
const err = ref(""); const info = ref(""); const busy = ref("");
const folder = ref(""); const scanStyle = ref("chill_buon");
const picked = ref<number[]>([]);
const prm = ref({ style: "chill_buon", count: 10, theme: "" });
const prompts = ref<Prompts | null>(null);
const newPl = ref({ style: "chill_buon", target_minutes: 65 });
const seoEdit = ref({ title: "", description: "" });
const fileEl = ref<HTMLInputElement | null>(null);
let timer: number | undefined;

const url = (p: string) => `${API_BASE}${p}`;
const sceneUrl = (k: string) => url(`/api/music/scenes/${k}/preview.jpg`);
const sceneLabel = (k?: string | null) => lib.value?.scenes.find((s) => s.key === k)?.label ?? "";
const imgTitle = (id: number | null) => lib.value?.images.find((i) => i.id === id)?.title ?? "";
const fileUrl = (a: Asset) => url(`/api/workspaces/${wsId.value}/music/assets/${a.id}/file`);
const mmss = (s: number | null | undefined) => { if (s == null) return "—"; const t = Math.floor(s); const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), x = t % 60; return h ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}` : `${m}:${String(x).padStart(2, "0")}`; };
const STYLE = computed(() => Object.fromEntries((lib.value?.presets ?? []).map((p) => [p.key, p.label])));
const ST: Record<string, [string, string]> = { draft: ["chưa dựng", ""], rendering: ["đang dựng", "warn"], rendered: ["đã dựng", "ok"], failed: ["lỗi", "bad"], submitted: ["đã gửi duyệt", "ok"] };

async function act(label: string, fn: () => Promise<unknown>) {
  busy.value = label; err.value = ""; info.value = "";
  try { await fn(); } catch (e) { err.value = (e as Error).message; } finally { busy.value = ""; }
}
async function load() {
  if (!wsId.value) return;
  await act("load", async () => {
    lib.value = await api.get<Lib>(`/api/workspaces/${wsId.value}/music`);
    folder.value = lib.value.folder ?? "";
    pls.value = await api.get<Playlist[]>(`/api/workspaces/${wsId.value}/music/playlists`);
    if (!pl.value && pls.value.length) selPl.value = pls.value[0].id;
  });
}
watch(wsId, () => { selPl.value = null; load(); }, { immediate: true });
watch(pl, (p) => { if (p) seoEdit.value = { title: p.seo.title, description: p.seo.description }; });

// poll while something renders
function poll() {
  clearInterval(timer);
  if (pls.value.some((p) => p.status === "rendering")) {
    timer = window.setInterval(async () => {
      pls.value = await api.get<Playlist[]>(`/api/workspaces/${wsId.value}/music/playlists`);
      if (!pls.value.some((p) => p.status === "rendering")) { clearInterval(timer); info.value = "Dựng xong."; }
    }, 2000);
  }
}
watch(pls, poll, { deep: true });
onUnmounted(() => clearInterval(timer));

const saveFolder = () => act("f", async () => { lib.value = await api.put<Lib>(`/api/workspaces/${wsId.value}/music/folder`, { path: folder.value || null }); info.value = "Đã lưu thư mục. App sẽ tự kiểm tra thư mục này vài phút một lần."; });
const scan = () => act("s", async () => {
  const r = await api.post<Lib & { scan: { tracks: number; images: number; duplicates: number; skipped: { file: string; reason: string }[] } }>(`/api/workspaces/${wsId.value}/music/scan`, { style: scanStyle.value });
  lib.value = r;
  info.value = `Đã nhập ${r.scan.tracks} bài, ${r.scan.images} ảnh. Bỏ qua ${r.scan.duplicates} file đã có.` + (r.scan.skipped.length ? ` Không nhập: ${r.scan.skipped.map((x) => `${x.file} (${x.reason})`).join(", ")}.` : "");
});
const uploadFiles = () => act("u", async () => {
  const files = Array.from(fileEl.value?.files ?? []); let n = 0;
  for (const f of files) { const fd = new FormData(); fd.append("file", f); fd.append("style", scanStyle.value); const r = await api.upload<Lib & { upload: { outcome: string } }>(`/api/workspaces/${wsId.value}/music/upload`, fd); lib.value = r; if (r.upload.outcome === "imported") n++; }
  info.value = `Đã nhập ${n}/${files.length} file.`; if (fileEl.value) fileEl.value.value = "";
});
const patchAsset = (a: Asset, body: Record<string, unknown>) => act("p", async () => { lib.value = await api.patch<Lib>(`/api/workspaces/${wsId.value}/music/assets/${a.id}`, body); });
const confirmRights = () => act("r", async () => {
  const r = await api.post<Lib & { confirmed: number }>(`/api/workspaces/${wsId.value}/music/rights`, { ids: picked.value });
  lib.value = r; info.value = `Đã ghi nhận xác nhận của bạn cho ${r.confirmed} bài.`; picked.value = [];
});
const allPicked = computed({ get: () => !!lib.value?.tracks.length && picked.value.length === lib.value.tracks.length, set: (v) => { picked.value = v ? (lib.value?.tracks ?? []).map((t) => t.id) : []; } });

const genPrompts = () => act("g", async () => { prompts.value = await api.post<Prompts>("/api/music/suno-prompts", { ...prm.value, theme: prm.value.theme || null }); });
const copy = async (t: string) => { await navigator.clipboard.writeText(t); info.value = "Đã chép."; };

function upsert(p: Playlist) { const i = pls.value.findIndex((x) => x.id === p.id); if (i >= 0) pls.value.splice(i, 1, p); else pls.value.unshift(p); selPl.value = p.id; }
const createPl = (fromPicked = false) => act("c", async () => {
  upsert(await api.post<Playlist>(`/api/workspaces/${wsId.value}/music/playlists`, fromPicked ? { track_ids: picked.value, style: scanStyle.value } : newPl.value));
  tab.value = "pl";
});
const patchPl = (body: Record<string, unknown>) => act("pp", async () => { upsert(await api.patch<Playlist>(`/api/workspaces/${wsId.value}/music/playlists/${pl.value!.id}`, body)); });
function move(i: number, d: number) { const ids = [...pl.value!.track_ids]; const j = i + d; if (j < 0 || j >= ids.length) return; [ids[i], ids[j]] = [ids[j], ids[i]]; patchPl({ track_ids: ids }); }
function removeTrack(i: number) { const ids = [...pl.value!.track_ids]; ids.splice(i, 1); patchPl({ track_ids: ids }); }
const addable = computed(() => (lib.value?.tracks ?? []).filter((t) => t.status === "active" && !pl.value?.track_ids.includes(t.id)));
const addId = ref<number | null>(null);
const aiCount = ref(2);
const aiPrompt = ref("");
const generated = ref<number[]>([]);
const makePhotos = () => act("ai", async () => {
  const r = await api.post<Lib & { generated: number[] }>(`/api/workspaces/${wsId.value}/music/playlists/${pl.value!.id}/photos`, { count: aiCount.value, prompt: aiPrompt.value || null });
  lib.value = r; generated.value = r.generated;
  info.value = `Đã tạo ${r.generated.length} ảnh. Bấm "Dùng ảnh này" để chọn.`;
});
const imgById = (id: number) => lib.value?.images.find((i) => i.id === id);
const render = () => act("d", async () => { upsert(await api.post<Playlist>(`/api/workspaces/${wsId.value}/music/playlists/${pl.value!.id}/render`)); });
const shorts = () => act("sh", async () => { upsert(await api.post<Playlist>(`/api/workspaces/${wsId.value}/music/playlists/${pl.value!.id}/shorts`, { count: 3, seconds: 30 })); info.value = "Đã cắt Shorts."; });
const saveSeo = () => patchPl({ seo: seoEdit.value });
const submit = () => act("sub", async () => { upsert(await api.post<Playlist>(`/api/workspaces/${wsId.value}/music/playlists/${pl.value!.id}/submit`)); info.value = "Đã gửi vào Hàng chờ duyệt."; });
const submitShort = (i: number) => act("ss" + i, async () => { upsert(await api.post<Playlist>(`/api/workspaces/${wsId.value}/music/playlists/${pl.value!.id}/shorts/${i}/submit`)); info.value = "Đã gửi Short vào Hàng chờ duyệt."; });
const delPl = () => act("x", async () => { await api.del(`/api/workspaces/${wsId.value}/music/playlists/${pl.value!.id}`); pls.value = pls.value.filter((p) => p.id !== selPl.value); selPl.value = pls.value[0]?.id ?? null; });
</script>

<template>
  <h1>Playlist nhạc</h1>
  <p class="sub">Bạn tạo bài trên Suno và lưu file vào một thư mục. App nhập bài, ghép thành video playlist dài có sóng nhạc và tên bài, viết mô tả có mốc thời gian, cắt Shorts, rồi đưa vào Hàng chờ duyệt.</p>
  <WorkspacePicker />
  <div v-if="err" class="error">{{ err }}</div>
  <div v-if="info" class="info">{{ info }}</div>

  <div class="row tabs" style="margin-bottom:12px">
    <button :class="{ on: tab === 'lib' }" @click="tab = 'lib'">Thư viện bài hát <span class="muted">{{ lib?.summary.active_tracks ?? 0 }}</span></button>
    <button :class="{ on: tab === 'suno' }" @click="tab = 'suno'">Prompt cho Suno</button>
    <button :class="{ on: tab === 'art' }" @click="tab = 'art'">Hình ảnh từng bài</button>
    <button :class="{ on: tab === 'pl' }" @click="tab = 'pl'">Playlist video <span class="muted">{{ pls.length }}</span></button>
  </div>

  <!-- LIBRARY -->
  <template v-if="tab === 'lib' && lib">
    <div class="card" style="margin-bottom:12px">
      <label style="margin-top:0">Thư mục bạn lưu bài tải từ Suno (trên máy này)</label>
      <div class="row">
        <input v-model="folder" placeholder="Ví dụ: D:\Suno" style="flex:1" />
        <button :disabled="!!busy" @click="saveFolder">Lưu thư mục</button>
        <select v-model="scanStyle" style="width:auto"><option v-for="p in lib.presets" :key="p.key" :value="p.key">{{ p.label }}</option></select>
        <button class="primary" :disabled="!!busy || !lib.folder" @click="scan">{{ busy === 's' ? "Đang quét…" : "Quét ngay" }}</button>
      </div>
      <div class="tiny muted" style="margin-top:6px">Nhận MP3, WAV, M4A, FLAC và ảnh JPG/PNG (dùng làm ảnh nền). File .txt cùng tên bài được nhập làm lời. Bài mới được gán dòng nhạc đang chọn.</div>
      <div class="row" style="margin-top:8px"><span class="small">Hoặc chọn file:</span><input ref="fileEl" type="file" multiple accept="audio/*,image/*" style="width:auto" />
        <button :disabled="!!busy" @click="uploadFiles">{{ busy === 'u' ? "Đang nhập…" : "Nhập file" }}</button></div>
    </div>

    <div class="row stats">
      <div class="card"><div class="stat">{{ lib.summary.active_tracks }}</div><div class="tiny muted">bài đang dùng</div></div>
      <div class="card"><div class="stat">{{ lib.summary.minutes }}</div><div class="tiny muted">phút nhạc</div></div>
      <div class="card"><div class="stat" :class="{ badT: lib.summary.unconfirmed }">{{ lib.summary.unconfirmed }}</div><div class="tiny muted">bài chưa xác nhận quyền</div></div>
      <div class="card"><div class="stat">{{ lib.images.length }}</div><div class="tiny muted">ảnh nền</div></div>
    </div>

    <div class="card row bar" style="margin:12px 0">
      <span class="small">Đã chọn {{ picked.length }} bài</span>
      <button :disabled="!picked.length || !!busy" @click="confirmRights">Tôi xác nhận đã tạo bằng gói Suno trả phí, lời không chép bài khác</button>
      <button class="primary" :disabled="!picked.length || !!busy" @click="createPl(true)">Tạo playlist từ bài đã chọn</button>
    </div>

    <div class="card tablecard">
      <table>
        <thead><tr><th><input v-model="allPicked" type="checkbox" class="cb" /></th><th>Bài hát</th><th>Dòng nhạc</th><th>Dài</th><th>Nghe thử</th><th>Quyền sử dụng</th><th>Dùng</th><th></th></tr></thead>
        <tbody>
          <tr v-if="!lib.tracks.length"><td colspan="8" class="muted">Chưa có bài nào. Lưu bài Suno vào thư mục ở trên rồi bấm Quét ngay.</td></tr>
          <tr v-for="t in lib.tracks" :key="t.id" :class="{ off: t.status !== 'active' }">
            <td><input v-model="picked" type="checkbox" :value="t.id" class="cb" /></td>
            <td><input :value="t.title" style="min-width:200px" @change="patchAsset(t, { title: ($event.target as HTMLInputElement).value })" />
              <div class="tiny muted">{{ t.original_name }}<span v-if="t.lyrics"> · có lời</span></div></td>
            <td><select :value="t.style ?? ''" style="width:auto" @change="patchAsset(t, { style: ($event.target as HTMLSelectElement).value })">
              <option value="">—</option><option v-for="p in lib.presets" :key="p.key" :value="p.key">{{ p.label }}</option></select></td>
            <td class="nowrap">{{ mmss(t.duration_s) }}</td>
            <td><audio :src="fileUrl(t)" controls preload="none" style="height:32px;width:220px"></audio></td>
            <td><span v-if="t.rights_confirmed" class="pill ok">đã xác nhận</span><span v-else class="pill warn">chưa xác nhận</span></td>
            <td class="nowrap">{{ t.used_in_playlists }} playlist</td>
            <td><button class="mini" @click="patchAsset(t, { status: t.status === 'active' ? 'rejected' : 'active' })">{{ t.status === "active" ? "Bỏ" : "Dùng lại" }}</button></td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-if="lib.images.length" class="card" style="margin-top:12px">
      <b>Ảnh trong thư viện</b> <span class="tiny muted">Ảnh trùng tên với bài hát sẽ tự gắn cho bài đó.</span>
      <div class="sgrid"><div v-for="im in lib.images" :key="im.id" class="si"><img :src="fileUrl(im)" /><span class="tiny">{{ im.title }}</span></div></div>
    </div>
  </template>

  <!-- SUNO PROMPTS -->
  <template v-if="tab === 'suno'">
    <div class="card" style="margin-bottom:12px">
      <div class="row">
        <select v-model="prm.style" style="width:auto"><option v-for="p in lib?.presets ?? []" :key="p.key" :value="p.key">{{ p.label }}</option></select>
        <input v-model.number="prm.count" type="number" min="1" max="30" style="width:80px" />
        <input v-model="prm.theme" placeholder="Chủ đề chung (không bắt buộc), ví dụ: mưa đêm Sài Gòn" style="flex:1" />
        <button class="primary" :disabled="!!busy" @click="genPrompts">Tạo gợi ý</button>
      </div>
      <div class="tiny muted" style="margin-top:6px">App không đăng nhập hay điều khiển Suno (Suno không có API chính thức). Bạn chép gợi ý sang Suno, tạo bài, rồi tải về thư mục nhạc.</div>
    </div>
    <template v-if="prompts">
      <div class="card" style="margin-bottom:12px">
        <ol class="small"><li v-for="s in prompts.steps" :key="s">{{ s }}</li></ol>
        <label>Style of Music</label>
        <div class="row"><input :value="prompts.style" readonly style="flex:1" /><button @click="copy(prompts.style)">Chép</button></div>
        <label>Exclude Styles</label>
        <div class="row"><input :value="prompts.exclude" readonly style="flex:1" /><button @click="copy(prompts.exclude)">Chép</button></div>
      </div>
      <div class="card tablecard">
        <table><thead><tr><th>#</th><th>Tên bài</th><th>Gợi ý lời (dán vào Write Lyrics)</th><th></th></tr></thead>
          <tbody><tr v-for="(s, i) in prompts.songs" :key="i"><td>{{ i + 1 }}</td><td class="nowrap"><b>{{ s.title }}</b></td>
            <td class="small">{{ s.lyrics_brief }}<div class="tiny muted mono">{{ s.structure }}</div></td>
            <td><button class="mini" @click="copy(s.title + '\n' + s.lyrics_brief + '\n' + s.structure)">Chép</button></td></tr></tbody></table>
      </div>
    </template>
  </template>

  <!-- PER-SONG VISUALS -->
  <template v-if="tab === 'art' && lib">
    <div class="card" style="margin-bottom:12px">
      <b>Cảnh hoạt hình 2D</b>
      <div class="tiny muted" style="margin:4px 0 8px">Mỗi bài có một cảnh vẽ chuyển động riêng (mưa rơi, sao lấp lánh, cánh hoa bay…), tự chọn theo tên và lời bài. Bạn có thể đổi cảnh, hoặc dùng ảnh riêng: tạo ảnh 2D bằng prompt gợi ý bên dưới, lưu vào thư mục nhạc trùng tên với bài (ví dụ "Mưa Đêm.mp3" và "Mưa Đêm.jpg"), rồi bấm Quét ngay.</div>
      <div class="scenes"><div v-for="s in lib.scenes" :key="s.key" class="si"><img :src="sceneUrl(s.key)" /><span class="tiny">{{ s.label }}</span></div></div>
    </div>
    <div class="card tablecard">
      <table>
        <thead><tr><th>Bài hát</th><th>Cảnh</th><th>Ảnh riêng</th><th>Prompt ảnh 2D (dán vào công cụ tạo ảnh)</th></tr></thead>
        <tbody>
          <tr v-if="!lib.tracks.length"><td colspan="4" class="muted">Chưa có bài nào.</td></tr>
          <tr v-for="t in lib.tracks.filter((x) => x.status === 'active')" :key="t.id">
            <td><b>{{ t.title }}</b></td>
            <td><select :value="t.scene ?? ''" style="width:auto" @change="patchAsset(t, { scene: ($event.target as HTMLSelectElement).value || null })">
              <option value="">Tự chọn theo bài</option><option v-for="s in lib.scenes" :key="s.key" :value="s.key">{{ s.label }}</option></select></td>
            <td><select :value="t.image_id ?? ''" style="width:auto;max-width:180px" @change="patchAsset(t, { image_id: ($event.target as HTMLSelectElement).value ? Number(($event.target as HTMLSelectElement).value) : null })">
              <option value="">Không (dùng cảnh vẽ)</option><option v-for="im in lib.images" :key="im.id" :value="im.id">{{ im.title }}</option></select>
              <img v-if="t.image_id" :src="url(`/api/workspaces/${wsId}/music/assets/${t.image_id}/file`)" class="thumbmini" /></td>
            <td class="small">{{ t.image_prompt }} <button class="mini" @click="copy(t.image_prompt ?? '')">Chép</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>

  <!-- PLAYLISTS -->
  <template v-if="tab === 'pl'">
    <div class="layout">
      <div class="card plist">
        <div class="small" style="margin-bottom:6px"><b>Tạo playlist tự động</b></div>
        <select v-model="newPl.style"><option v-for="p in lib?.presets ?? []" :key="p.key" :value="p.key">{{ p.label }}</option></select>
        <div class="row" style="margin-top:6px"><input v-model.number="newPl.target_minutes" type="number" min="3" max="240" style="width:80px" /><span class="small">phút</span>
          <button class="primary" :disabled="!!busy" @click="createPl(false)">Tạo</button></div>
        <div class="tiny muted" style="margin:4px 0 10px">Ưu tiên bài cùng dòng nhạc và bài ít được dùng.</div>
        <div v-for="p in pls" :key="p.id" :class="['pi', { sel: p.id === selPl }]" @click="selPl = p.id">
          <div class="small"><b>{{ p.title }}</b></div>
          <div class="tiny muted">{{ p.tracks.length }} bài · {{ mmss(p.duration_s ?? p.planned_duration_s) }} · <span :class="['pill', ST[p.status][1]]">{{ ST[p.status][0] }}</span></div>
        </div>
      </div>

      <div v-if="pl" class="main">
        <div class="card">
          <div class="row" style="justify-content:space-between">
            <input :value="pl.title" style="flex:1;font-weight:600" @change="patchPl({ title: ($event.target as HTMLInputElement).value })" />
            <span :class="['pill', ST[pl.status][1]]">{{ ST[pl.status][0] }}</span>
          </div>
          <div class="row small" style="margin-top:8px">
            <span>{{ pl.tracks.length }} bài · dự kiến {{ mmss(pl.planned_duration_s) }}</span>
            <label class="cbl"><span>Nối bài</span><input type="number" min="0" max="8" step="0.5" :value="pl.options.crossfade_s" style="width:70px;margin-left:6px" @change="patchPl({ options: { crossfade_s: Number(($event.target as HTMLInputElement).value) } })" /> giây</label>
            <label class="cbl"><input type="checkbox" class="cb" :checked="pl.options.waveform" @change="patchPl({ options: { waveform: ($event.target as HTMLInputElement).checked } })" />Sóng nhạc</label>
            <label class="cbl"><input type="checkbox" class="cb" :checked="pl.options.show_titles" @change="patchPl({ options: { show_titles: ($event.target as HTMLInputElement).checked } })" />Hiện tên bài</label>
            <label class="cbl">Kiểu hình <select :value="pl.options.visual" style="width:auto;margin-left:6px" @change="patchPl({ options: { visual: ($event.target as HTMLSelectElement).value } })">
              <option value="cinema">Điện ảnh (ảnh thật, chữ nghiêng, thanh phát nhạc)</option><option value="scenes">Hoạt hình 2D theo từng bài</option><option value="classic">Một ảnh nền tĩnh</option></select></label>
            <label class="cbl">Tên kênh hiển thị <input :value="pl.options.brand ?? ''" placeholder="Tên kênh" style="width:150px;margin-left:6px" @change="patchPl({ options: { brand: ($event.target as HTMLInputElement).value || null } })" /></label>
            <label class="cbl">{{ pl.options.visual === 'scenes' ? 'Ảnh thumbnail' : 'Ảnh nền' }} <select :value="pl.background_id ?? ''" style="width:auto;margin-left:6px" @change="patchPl({ background_id: ($event.target as HTMLSelectElement).value ? Number(($event.target as HTMLSelectElement).value) : null })">
              <option value="">{{ pl.options.visual === 'classic' ? 'Nền chữ tự tạo' : pl.options.visual === 'cinema' ? 'Chưa có ảnh (dùng cảnh vẽ)' : 'Cảnh của bài đầu' }}</option><option v-for="im in lib?.images ?? []" :key="im.id" :value="im.id">{{ im.title }}</option></select></label>
          </div>
          <div v-if="pl.options.visual === 'cinema'" class="cine">
            <div class="row small">
              <label class="cbl">Chữ lớn trên thumbnail <input :value="pl.options.thumb_title ?? ''" :placeholder="pl.tracks[0]?.title ?? 'Tên bài đầu'" style="width:200px;margin-left:6px" @change="patchPl({ options: { thumb_title: ($event.target as HTMLInputElement).value || null } })" /></label>
              <label class="cbl">Dòng phụ <input :value="pl.options.thumb_sub ?? ''" placeholder="...nhạc chill buồn tâm trạng" style="width:240px;margin-left:6px" @change="patchPl({ options: { thumb_sub: ($event.target as HTMLInputElement).value || null } })" /></label>
            </div>
            <div v-if="!pl.background_id" class="tiny" style="margin-top:6px;color:var(--warn)">Kiểu Điện ảnh cần một ảnh chân thực. Tạo ảnh bằng prompt dưới đây (ChatGPT, Gemini…), lưu vào thư mục nhạc, bấm Quét ngay ở Thư viện rồi chọn ở ô Ảnh nền.</div>
            <div class="tiny muted" style="margin-top:6px"><b>Prompt ảnh cho playlist này:</b> {{ pl.photo_prompt }} <button class="mini" @click="copy(pl.photo_prompt)">Chép</button></div>
            <div class="row small" style="margin-top:8px">
              <template v-if="lib?.ai_photos">
                <input v-model="aiPrompt" placeholder="Sửa prompt (để trống = dùng prompt ở trên)" style="flex:1" />
                <select v-model.number="aiCount" style="width:auto"><option :value="1">1 ảnh</option><option :value="2">2 ảnh</option><option :value="4">4 ảnh</option></select>
                <button class="primary" :disabled="!!busy" @click="makePhotos">{{ busy === 'ai' ? "Gemini đang vẽ…" : "Tạo ảnh bằng AI (Gemini)" }}</button>
              </template>
              <span v-else class="tiny muted">Muốn app tự tạo ảnh: thêm Gemini API key trong <router-link to="/settings">Cài đặt</router-link> (tính phí theo ảnh trên tài khoản Google của bạn).</span>
            </div>
            <div v-if="generated.length" class="sgrid">
              <div v-for="id in generated" :key="id" class="si"><img v-if="imgById(id)" :src="fileUrl(imgById(id)!)" />
                <button :disabled="pl.background_id === id" @click="patchPl({ background_id: id })">{{ pl.background_id === id ? "Đang dùng" : "Dùng ảnh này" }}</button></div>
            </div>
          </div>
          <div class="row" style="margin-top:10px">
            <button class="primary" :disabled="!!busy || pl.status === 'rendering'" @click="render">{{ pl.status === "rendering" ? `Đang dựng ${Math.round(pl.progress * 100)}%` : pl.render_url ? "Dựng lại video" : "Dựng video" }}</button>
            <button :disabled="!!busy || !pl.render_url || pl.stale" @click="shorts">{{ busy === 'sh' ? "Đang cắt…" : "Cắt 3 Shorts" }}</button>
            <button :disabled="!!busy || !pl.render_url || pl.stale" @click="submit">Gửi vào Hàng chờ duyệt</button>
            <button class="mini" :disabled="!!busy || !!pl.package_id" @click="delPl">Xoá</button>
          </div>
          <div v-if="pl.status === 'rendering'" class="bar2"><div :style="{ width: Math.round(pl.progress * 100) + '%' }"></div></div>
          <div v-if="pl.error" class="error" style="margin-top:8px">{{ pl.error }}</div>
          <div v-if="pl.stale" class="tiny" style="margin-top:6px;color:var(--warn)">Playlist đã thay đổi sau lần dựng trước: bấm Dựng lại video.</div>
          <div v-if="pl.rights_missing.length" class="tiny" style="margin-top:6px;color:var(--warn)">Chưa xác nhận quyền: {{ pl.rights_missing.join(", ") }}. Xác nhận trong Thư viện trước khi gửi duyệt.</div>
          <div v-if="pl.package_id" class="pk small">Gói video #{{ pl.package_id }} · <b>{{ pl.package_state === "awaiting_approval" ? "đang chờ bạn duyệt" : pl.package_state }}</b> · <router-link to="/approvals">Mở hàng chờ duyệt</router-link></div>
        </div>

        <div class="grid vid">
          <div class="card">
            <video v-if="pl.render_url" :src="url(pl.render_url) + '?v=' + (pl.duration_s ?? 0)" controls class="v169"></video>
            <div v-else class="muted small">Chưa dựng video.</div>
            <img v-if="pl.thumbnail_url" :src="url(pl.thumbnail_url) + '?v=' + (pl.duration_s ?? 0)" class="tb" style="margin-top:10px" />
          </div>
          <div class="card">
            <b>Thứ tự bài</b>
            <div v-for="(t, i) in pl.tracks" :key="t.id + '-' + i" class="srcrow small">
              <span class="mono">{{ mmss(pl.chapters[i]?.start) }}</span><span>{{ t.title }}<span v-if="pl.options.visual !== 'classic'" class="tiny muted"> · {{ t.image_id ? 'ảnh: ' + imgTitle(t.image_id) : sceneLabel(pl.chapters[i]?.scene ?? t.scene) || 'cảnh tự chọn' }}</span></span>
              <span class="tiny muted">{{ mmss(t.duration_s) }}</span>
              <button class="mini" @click="move(i, -1)">↑</button><button class="mini" @click="move(i, 1)">↓</button><button class="mini" @click="removeTrack(i)">✕</button>
            </div>
            <div class="row" style="margin-top:8px"><select v-model="addId" style="flex:1"><option :value="null">Thêm bài…</option><option v-for="t in addable" :key="t.id" :value="t.id">{{ t.title }} ({{ mmss(t.duration_s) }})</option></select>
              <button :disabled="!addId" @click="patchPl({ track_ids: [...pl.track_ids, addId] }); addId = null">Thêm</button></div>
          </div>
        </div>

        <div class="card">
          <b>Tiêu đề và mô tả YouTube</b>
          <label>Tiêu đề ({{ seoEdit.title.length }}/100)</label><input v-model="seoEdit.title" maxlength="100" />
          <label>Mô tả (mốc thời gian tự tạo từ thứ tự bài)</label><textarea v-model="seoEdit.description" rows="10"></textarea>
          <div class="row" style="margin-top:6px"><button :disabled="!!busy" @click="saveSeo">Lưu</button><span class="tiny muted">Thẻ: {{ pl.seo.tags.join(", ") }}</span></div>
        </div>

        <div v-if="pl.shorts.length" class="card">
          <b>Shorts</b>
          <div class="sgrid">
            <div v-for="(s, i) in pl.shorts" :key="i" class="si">
              <video :src="url(s.url)" controls class="v916" style="max-height:320px"></video>
              <span class="tiny">{{ s.title }} · từ {{ mmss(s.start) }}</span>
              <button :disabled="!!busy || !!s.package_id" @click="submitShort(i)">{{ s.package_id ? "Đã gửi duyệt" : "Gửi duyệt" }}</button>
            </div>
          </div>
        </div>
      </div>
      <div v-else class="card muted">Chưa có playlist. Tạo playlist tự động ở bên trái, hoặc chọn bài trong Thư viện.</div>
    </div>
  </template>
</template>

<style scoped>
.stats .card { flex: 1; min-width: 140px; padding: 12px 16px; }
.badT { color: var(--bad); }
.mini { padding: 2px 8px; font-size: 12px; }
.tabs button { padding: 5px 14px; border-radius: 99px; font-size: 13px; }
.layout { display: grid; grid-template-columns: 270px 1fr; gap: 14px; align-items: start; }
.plist { padding: 10px; position: sticky; top: 16px; }
.pi { padding: 9px; border-radius: 8px; cursor: pointer; }
.pi:hover, .pi.sel { background: var(--surface-2); }
.main { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.tablecard { padding: 0; overflow: auto; }
tr.off { opacity: .45; }
.cb { width: auto; margin: 0 4px 0 0; }
.nowrap { white-space: nowrap; }
.cbl { display: flex; align-items: center; margin: 0; color: var(--text); font-size: 13px; }
.vid { grid-template-columns: 1.3fr 1fr; align-items: start; }
.v169 { width: 100%; aspect-ratio: 16/9; background: #000; border-radius: 8px; }
.v916 { width: 100%; aspect-ratio: 9/16; background: #000; border-radius: 8px; }
.tb { width: 100%; aspect-ratio: 16/9; object-fit: cover; border-radius: 8px; }
.sgrid { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 10px; margin-top: 10px; }
.si { border: 1px solid var(--line); border-radius: 8px; padding: 6px; display: flex; flex-direction: column; gap: 4px; }
.si img { width: 100%; aspect-ratio: 16/10; object-fit: cover; border-radius: 5px; }
.srcrow { padding: 5px 0; border-bottom: 1px dashed var(--line); display: flex; gap: 8px; align-items: center; }
.srcrow > span:nth-child(2) { flex: 1; }
.scenes { display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; }
.scenes img { width: 100%; aspect-ratio: 16/9; object-fit: cover; border-radius: 5px; }
.thumbmini { display: block; width: 96px; aspect-ratio: 16/9; object-fit: cover; border-radius: 4px; margin-top: 4px; }
.pk { margin-top: 10px; background: var(--ok-soft); padding: 8px 10px; border-radius: 8px; }
.cine { margin-top: 10px; padding: 10px; border: 1px dashed var(--line); border-radius: 8px; }
.bar2 { height: 6px; background: var(--surface-2); border-radius: 99px; margin-top: 10px; overflow: hidden; }
.bar2 div { height: 100%; background: var(--accent, #2563eb); transition: width .5s; }
</style>
