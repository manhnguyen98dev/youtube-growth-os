<script setup lang="ts">
// Shows "Có bản mới" when the installed app finds a newer signed release; one click installs and restarts.
import { onMounted, onUnmounted, ref } from "vue";
import { IS_DESKTOP } from "../api";

interface UpdateInfo { version: string; current: string; notes: string | null; date: string | null }
const info = ref<UpdateInfo | null>(null);
const state = ref<"idle" | "installing" | "error">("idle");
const err = ref("");
const hidden = ref(false);
let timer: number | undefined;

async function check() {
  if (!IS_DESKTOP) return;
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    info.value = await invoke<UpdateInfo | null>("update_check");
  } catch { /* offline or feed not published yet: try again later */ }
}

async function install() {
  state.value = "installing"; err.value = "";
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("update_install");              // the app closes and restarts on the new version
  } catch (e) {
    state.value = "error";
    err.value = String(e);
  }
}

onMounted(() => { setTimeout(check, 8000); timer = window.setInterval(check, 6 * 3600 * 1000); window.addEventListener("growthos:update-check", onAsk); });
onUnmounted(() => { window.clearInterval(timer); window.removeEventListener("growthos:update-check", onAsk); });
const onAsk = () => { hidden.value = false; check(); };
</script>

<template>
  <div v-if="info && !hidden" class="upd">
    <div class="txt">
      <b>Có bản mới {{ info.version }}</b> <span class="muted">(đang dùng {{ info.current }})</span>
      <div v-if="info.notes" class="notes">{{ info.notes }}</div>
      <div v-if="state === 'installing'" class="small">Đang tải và cài đặt… App sẽ tự mở lại sau khoảng một phút. Dữ liệu của bạn được giữ nguyên.</div>
      <div v-if="state === 'error'" class="small err">Cập nhật lỗi: {{ err }}</div>
    </div>
    <button class="primary" :disabled="state === 'installing'" @click="install">{{ state === "installing" ? "Đang cập nhật…" : "Cập nhật" }}</button>
    <button class="mini" :disabled="state === 'installing'" @click="hidden = true">Để sau</button>
  </div>
</template>

<style scoped>
.upd { display: flex; gap: 12px; align-items: center; background: var(--ok-soft, #e8f5ec); border: 1px solid var(--line); border-radius: 10px; padding: 10px 14px; margin-bottom: 14px; }
.txt { flex: 1; font-size: 14px; }
.notes { font-size: 13px; white-space: pre-line; margin-top: 4px; opacity: .85; }
.err { color: var(--bad); }
.mini { padding: 4px 10px; font-size: 12px; }
</style>
