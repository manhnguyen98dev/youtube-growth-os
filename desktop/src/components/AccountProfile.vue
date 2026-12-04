<script setup lang="ts">
// Per-channel account record: owner Gmail, backup managers, recovery. Never passwords.
import { ref, watch } from "vue";
import { api } from "../api";

interface Manager { email: string; role: string; added_on: string | null; note: string | null }
interface Profile {
  owner_email: string; brand_account: boolean; handle: string; channel_url: string; recovery_email: string;
  recovery_phone_hint: string; two_step: boolean; created_on: string; managers: Manager[]; notes: string;
}
const props = defineProps<{ wsId: number; compact?: boolean }>();
const p = ref<Profile | null>(null);
const msg = ref("");
const err = ref("");
const saving = ref(false);
const ROLES: [string, string][] = [["owner", "Chủ sở hữu"], ["manager", "Người quản lý"], ["editor", "Người chỉnh sửa"],
  ["limited_editor", "Chỉnh sửa (hạn chế)"], ["subtitle_editor", "Phụ đề"], ["viewer", "Người xem"]];

async function load() {
  err.value = ""; msg.value = "";
  try { p.value = await api.get<Profile>(`/api/workspaces/${props.wsId}/account-profile`); } catch (e) { err.value = (e as Error).message; }
}
watch(() => props.wsId, load, { immediate: true });

const today = () => new Date().toISOString().slice(0, 10);
const addManager = () => p.value?.managers.push({ email: "", role: "manager", added_on: today(), note: null });
async function save() {
  if (!p.value) return;
  saving.value = true; err.value = ""; msg.value = "";
  try {
    const body = { ...p.value, managers: p.value.managers.filter((m) => m.email.trim()) };
    p.value = await api.put<Profile>(`/api/workspaces/${props.wsId}/account-profile`, body);
    msg.value = "Đã lưu";
  } catch (e) { err.value = (e as Error).message; } finally { saving.value = false; }
}
const hasBackup = () => !!p.value?.managers.some((m) => m.email && (m.role === "owner" || m.role === "manager"));
</script>

<template>
  <div class="card prof">
    <div class="row" style="justify-content: space-between">
      <h2 style="margin:0">Hồ sơ tài khoản</h2>
      <span v-if="p" class="pill" :class="hasBackup() ? 'ok' : 'bad'">{{ hasBackup() ? "Có quản lý dự phòng" : "Chưa có quản lý dự phòng" }}</span>
    </div>
    <p class="muted small">Ghi lại Gmail nào sở hữu kênh và ai có quyền, để không mất kênh khi có sự cố. App <b>không lưu mật khẩu</b>.</p>
    <div v-if="err" class="error">{{ err }}</div>
    <template v-if="p">
      <div class="pgrid">
        <label>Gmail chủ kênh<input v-model="p.owner_email" placeholder="kenh.abc@gmail.com" /></label>
        <label>Handle kênh<input v-model="p.handle" placeholder="@muademchill" /></label>
        <label>Email khôi phục<input v-model="p.recovery_email" placeholder="email dự phòng" /></label>
        <label>SĐT khôi phục (chỉ 3–4 số cuối)<input v-model="p.recovery_phone_hint" placeholder="…1234" /></label>
        <label>Ngày tạo kênh<input v-model="p.created_on" type="date" /></label>
        <label>Link kênh<input v-model="p.channel_url" placeholder="https://www.youtube.com/@…" /></label>
      </div>
      <div class="row checks">
        <label class="inline"><input type="checkbox" v-model="p.brand_account" /> Tài khoản thương hiệu (thêm được người quản lý)</label>
        <label class="inline"><input type="checkbox" v-model="p.two_step" /> Đã bật xác minh 2 bước</label>
      </div>
      <h3>Người có quyền trên kênh</h3>
      <p class="muted small" style="margin-top:0">Thêm trong YouTube Studio → Cài đặt → Quyền → Mời, rồi ghi lại ở đây.
        <a href="https://studio.youtube.com/channel/UC/settings/permissions" target="_blank">Mở trang Quyền</a></p>
      <div v-for="(m, i) in p.managers" :key="i" class="mrow">
        <input v-model="m.email" placeholder="email" />
        <select v-model="m.role"><option v-for="r in ROLES" :key="r[0]" :value="r[0]">{{ r[1] }}</option></select>
        <input v-model="m.added_on" type="date" />
        <button class="mini" @click="p.managers.splice(i, 1)">×</button>
      </div>
      <button class="mini" @click="addManager">+ Thêm người</button>
      <label v-if="!compact">Ghi chú<textarea v-model="p.notes" rows="2" placeholder="vd: Gmail dự phòng giữ ở máy văn phòng"></textarea></label>
      <div class="row" style="margin-top:10px">
        <button class="primary" :disabled="saving" @click="save">{{ saving ? "Đang lưu…" : "Lưu hồ sơ" }}</button>
        <span v-if="msg" class="small okT">✓ {{ msg }}</span>
      </div>
    </template>
  </div>
</template>

<style scoped>
.pgrid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 4px 14px; }
.checks { gap: 18px; margin: 8px 0; flex-wrap: wrap; }
.inline { display: flex; gap: 6px; align-items: center; font-size: 13.5px; }
.inline input { width: auto; }
.mrow { display: grid; grid-template-columns: 1fr 170px 150px 34px; gap: 8px; margin-bottom: 6px; }
h3 { font-size: 14px; margin: 14px 0 4px; }
.okT { color: #1d7a45; }
.mini { padding: 4px 10px; font-size: 12px; }
</style>
