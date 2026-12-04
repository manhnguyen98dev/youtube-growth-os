<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../api";
import { store } from "../store";
import { appVersion } from "../version";
import { IS_DESKTOP } from "../api";

const version = appVersion();
const upd = ref<{ state: "idle" | "checking" | "none" | "found" | "error"; text: string }>({ state: "idle", text: "" });
async function checkUpdate() {
  if (!IS_DESKTOP) { upd.value = { state: "error", text: "Chỉ kiểm tra được trong app cài trên máy." }; return; }
  upd.value = { state: "checking", text: "" };
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    const r = await invoke<{ version: string } | null>("update_check");
    upd.value = r ? { state: "found", text: `Có bản mới ${r.version}. Thanh "Cập nhật" sẽ hiện ở đầu trang.` } : { state: "none", text: "Bạn đang dùng bản mới nhất." };
    if (r) window.dispatchEvent(new Event("growthos:update-check"));
  } catch (e) {
    upd.value = { state: "error", text: `Không kiểm tra được: ${String(e)}. Nếu lỗi nhắc tới chữ ký hoặc pubkey, hãy tải và cài tay bản mới nhất một lần.` };
  }
}

interface Item { name: string; label: string; used_for: string; get_url: string; configured: boolean; source: string | null; hint: string | null; env_var: string }
interface Voice { voice_id: string; name: string; category: string | null; labels: Record<string, string>; preview_url: string | null }
interface WsVoice { voice_id?: string; voice_name?: string; model_id?: string }

const items = ref<Item[]>([]);
const storeKind = ref("");
const draft = ref<Record<string, string>>({});
const tests = ref<Record<string, { ok: boolean | null; message: string }>>({});
const voices = ref<Voice[]>([]);
interface Model { id: string; label: string; languages: string[] }
const models = ref<Model[]>([]);
const modelsFor = (lang: string) => { const l = (lang || "en").split("-")[0]; return models.value.filter((m) => !m.languages?.length || m.languages.includes(l)); };
const wsVoice = ref<Record<number, WsVoice>>({});
const err = ref(""); const info = ref(""); const busy = ref("");

async function load() {
  try {
    const r = await api.get<{ store: string; items: Item[] }>("/api/settings/integrations");
    items.value = r.items; storeKind.value = r.store;
    for (const w of store.workspaces) wsVoice.value[w.id] = (await api.get<{ voice: WsVoice }>(`/api/workspaces/${w.id}/voice`)).voice;
    if (items.value.find((i) => i.name === "elevenlabs_api_key")?.configured) {
      try { const v = await api.get<{ voices: Voice[]; models: Model[] }>("/api/settings/elevenlabs/voices"); voices.value = v.voices; models.value = v.models; }
      catch (e) { err.value = (e as Error).message; }
    }
  } catch (e) { err.value = (e as Error).message; }
}
onMounted(async () => { if (!store.workspaces.length) await store.refresh(); await load(); });

async function act(label: string, fn: () => Promise<unknown>) {
  busy.value = label; err.value = ""; info.value = "";
  try { await fn(); } catch (e) { err.value = (e as Error).message; } finally { busy.value = ""; }
}
const save = (i: Item) => act(`s${i.name}`, async () => {
  await api.put(`/api/settings/integrations/${i.name}`, { value: draft.value[i.name] });
  draft.value[i.name] = ""; info.value = `Đã lưu ${i.label}.`; await load(); await test(i);
});
const remove = (i: Item) => act(`d${i.name}`, async () => { await api.del(`/api/settings/integrations/${i.name}`); info.value = `Đã xoá ${i.label}.`; await load(); });
const test = (i: Item) => act(`t${i.name}`, async () => { tests.value[i.name] = await api.post(`/api/settings/integrations/${i.name}/test`); });
const setVoice = (wsId: number, voiceId: string, model?: string) => act(`v${wsId}`, async () => {
  const v = voices.value.find((x) => x.voice_id === voiceId);
  const r = await api.put<{ projects_updated: number }>(`/api/workspaces/${wsId}/voice`, voiceId ? { voice_id: voiceId, voice_name: v?.name, model_id: (model ?? wsVoice.value[wsId]?.model_id) || null } : {});
  info.value = voiceId ? `Đã đặt giọng ${v?.name}. ${r.projects_updated ? `${r.projects_updated} dự án đang sản xuất được tạo lại giọng.` : ""}` : "Đã bỏ giọng ElevenLabs cho kênh này.";
  await load();
});
let audio: HTMLAudioElement | null = null;
const preview = (v: Voice) => { audio?.pause(); if (v.preview_url) { audio = new Audio(v.preview_url); audio.play(); } };
const STORE: Record<string, string> = {
  windows_credential_manager: "Windows Credential Manager (mã hoá theo tài khoản Windows của bạn)",
  os_keyring: "Kho mật khẩu của hệ điều hành",
  local_file_dev_only: "File cục bộ (chỉ dùng khi phát triển, không có kho mật khẩu hệ điều hành)",
};
const SRC: Record<string, string> = { environment: "từ biến môi trường", app_settings: "lưu trong app" };
</script>

<template>
  <h1>Cài đặt</h1>
  <p class="sub">Các key dùng chung cho mọi kênh. Key không bao giờ hiển thị lại, không ghi vào cơ sở dữ liệu hay log. Nơi lưu: <b>{{ STORE[storeKind] ?? storeKind }}</b>.</p>
  <div v-if="err" class="error">{{ err }}</div>
  <div v-if="info" class="info">{{ info }}</div>

  <div class="card" style="margin-bottom:14px">
    <h2>Phiên bản</h2>
    <div class="row" style="gap:12px; flex-wrap: wrap">
      <span>Đang dùng <b>{{ version }}</b></span>
      <button :disabled="upd.state === 'checking'" @click="checkUpdate">{{ upd.state === "checking" ? "Đang kiểm tra…" : "Kiểm tra cập nhật" }}</button>
      <a href="https://github.com/manhnguyen98dev/youtube-growth-os-releases/releases/latest" target="_blank" class="small">Tải bản mới nhất</a>
    </div>
    <div v-if="upd.text" class="small" :class="upd.state === 'error' ? 'error' : 'muted'" style="margin-top:8px">{{ upd.text }}</div>
  </div>

  <div class="card">
    <h2>Kết nối dịch vụ</h2>
    <div v-for="i in items" :key="i.name" class="it">
      <div class="nm"><b>{{ i.label }}</b><div class="tiny muted">{{ i.used_for }} · <a :href="i.get_url" target="_blank">lấy key</a></div></div>
      <div class="st">
        <span v-if="i.configured" class="pill ok">đã có {{ i.hint }}</span><span v-else class="pill">chưa có</span>
        <div v-if="i.source" class="tiny muted">{{ SRC[i.source] }}</div>
      </div>
      <div class="row inp">
        <input v-model="draft[i.name]" type="password" autocomplete="off" :placeholder="i.configured ? 'Nhập key mới để thay' : 'Dán key vào đây'" />
        <button class="primary" :disabled="!draft[i.name] || !!busy" @click="save(i)">Lưu</button>
        <button :disabled="!i.configured || !!busy" @click="test(i)">{{ busy === `t${i.name}` ? "Đang thử…" : "Kiểm tra" }}</button>
        <button v-if="i.source === 'app_settings'" class="danger" :disabled="!!busy" @click="remove(i)">Xoá</button>
      </div>
      <div v-if="tests[i.name]" class="tr small" :class="tests[i.name].ok ? 'okT' : tests[i.name].ok === false ? 'badT' : 'muted'">{{ tests[i.name].ok ? "✓" : tests[i.name].ok === false ? "✗" : "•" }} {{ tests[i.name].message }}</div>
    </div>
  </div>

  <div class="card" style="margin-top:14px">
    <h2>Giọng đọc theo kênh (ElevenLabs)</h2>
    <div v-if="!voices.length" class="muted small">Thêm ElevenLabs API key ở trên để chọn giọng cho từng kênh. Mỗi lần tạo giọng sẽ trừ credit trong tài khoản ElevenLabs của bạn; app lưu lại từng câu đã tạo để không trả tiền hai lần.</div>
    <div v-else v-for="w in store.workspaces" :key="w.id" class="it vrow">
      <div class="nm"><b>{{ w.name }}</b><div class="tiny muted">{{ w.language }} · {{ w.market_country }}</div></div>
      <select :value="wsVoice[w.id]?.voice_id ?? ''" @change="setVoice(w.id, ($event.target as HTMLSelectElement).value)">
        <option value="">— Không dùng (giọng máy / tự thu) —</option>
        <option v-for="v in voices" :key="v.voice_id" :value="v.voice_id">{{ v.name }}{{ v.labels.accent ? ` · ${v.labels.accent}` : "" }}{{ v.labels.gender ? ` · ${v.labels.gender}` : "" }}</option>
      </select>
      <select :value="wsVoice[w.id]?.model_id ?? ''" :disabled="!wsVoice[w.id]?.voice_id" @change="setVoice(w.id, wsVoice[w.id]!.voice_id!, ($event.target as HTMLSelectElement).value)">
        <option value="">Tự chọn model tốt nhất cho tiếng {{ w.language }}</option>
        <option v-for="m in modelsFor(w.language)" :key="m.id" :value="m.id">{{ m.label }}</option>
      </select>
      <button :disabled="!wsVoice[w.id]?.voice_id" @click="preview(voices.find((v) => v.voice_id === wsVoice[w.id]?.voice_id)!)">▶ Nghe thử</button>
    </div>
  </div>
</template>

<style scoped>
.info { background: var(--ok-soft); color: var(--ok); padding: 10px 14px; border-radius: 8px; margin-bottom: 12px; }
.small { font-size: 12.5px; } .tiny { font-size: 11.5px; }
.it { display: grid; grid-template-columns: 260px 150px 1fr; gap: 12px; align-items: center; padding: 10px 0; border-top: 1px dashed var(--line); }
.it:first-of-type { border-top: 0; }
.inp input { flex: 1; min-width: 180px; }
.tr { grid-column: 2 / -1; }
.okT { color: var(--ok); } .badT { color: var(--bad); }
.vrow { grid-template-columns: 260px 1fr 1fr auto; }
</style>
