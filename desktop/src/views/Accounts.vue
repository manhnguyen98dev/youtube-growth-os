<script setup lang="ts">
// All channels' Gmail, managers and recovery status in one table: who owns what, what is still missing.
import { onMounted, ref } from "vue";
import { api } from "../api";

interface Row {
  workspace_id: number; name: string; status: string; market: string;
  profile: { owner_email: string; handle: string; recovery_email: string; recovery_phone_hint: string; two_step: boolean; managers: { email: string; role: string }[] };
  connected: { channel_id: string; title: string; is_mock: boolean } | null; has_backup_manager: boolean; missing: string[];
}
const data = ref<{ channels: Row[]; emails: { email: string; workspaces: number[] }[] } | null>(null);
const err = ref("");
const MISSING: Record<string, string> = { owner_email: "Gmail chủ", backup_manager: "Quản lý dự phòng", recovery: "Khôi phục", two_step: "Xác minh 2 bước", connected: "Đăng nhập Google" };
const ROLE: Record<string, string> = { owner: "chủ", manager: "quản lý", editor: "chỉnh sửa", limited_editor: "chỉnh sửa hạn chế", subtitle_editor: "phụ đề", viewer: "xem" };
onMounted(async () => { try { data.value = await api.get("/api/accounts/overview"); } catch (e) { err.value = (e as Error).message; } });
const nameOf = (id: number) => data.value?.channels.find((c) => c.workspace_id === id)?.name ?? `#${id}`;
</script>

<template>
  <h1>Tài khoản & email</h1>
  <p class="sub">Gmail của từng kênh, ai có quyền quản lý, và những gì còn thiếu để không mất kênh. Sửa trong trang của từng kênh. App không lưu mật khẩu.</p>
  <div v-if="err" class="error">{{ err }}</div>
  <template v-if="data">
    <div class="card" style="padding:0">
      <table class="t">
        <thead><tr><th>Kênh</th><th>Gmail chủ</th><th>Người có quyền</th><th>Kết nối app</th><th>Còn thiếu</th></tr></thead>
        <tbody>
          <tr v-for="c in data.channels" :key="c.workspace_id">
            <td><router-link :to="c.status === 'draft' ? `/new-channel?ws=${c.workspace_id}` : `/workspaces/${c.workspace_id}`"><b>{{ c.name }}</b></router-link>
              <span v-if="c.status === 'draft'" class="pill warn">nháp</span>
              <div class="muted small">{{ c.market }} {{ c.profile.handle }}</div></td>
            <td class="mono">{{ c.profile.owner_email || "—" }}</td>
            <td><div v-for="m in c.profile.managers" :key="m.email" class="small"><span class="mono">{{ m.email }}</span> <span class="muted">({{ ROLE[m.role] || m.role }})</span></div>
              <span v-if="!c.profile.managers.length" class="muted">—</span></td>
            <td><span v-if="c.connected" class="pill ok">{{ c.connected.title }}</span><span v-else class="muted">chưa</span></td>
            <td><span v-for="k in c.missing" :key="k" class="pill bad" style="margin:0 4px 4px 0">{{ MISSING[k] || k }}</span>
              <span v-if="!c.missing.length" class="pill ok">Đủ</span></td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="card" style="margin-top:14px">
      <h2 style="margin-top:0">Email theo số kênh</h2>
      <p class="muted small" style="margin-top:0">Một Gmail quản lý nhiều kênh thì tiện, nhưng nếu Gmail đó gặp sự cố thì ảnh hưởng tất cả các kênh đó.</p>
      <div v-for="e in data.emails" :key="e.email" class="erow">
        <span class="mono">{{ e.email }}</span>
        <span class="pill" :class="e.workspaces.length > 1 ? 'warn' : ''">{{ e.workspaces.length }} kênh</span>
        <span class="muted small">{{ e.workspaces.map(nameOf).join(", ") }}</span>
      </div>
      <p v-if="!data.emails.length" class="muted">Chưa ghi email nào.</p>
    </div>
  </template>
</template>

<style scoped>
.t { width: 100%; border-collapse: collapse; font-size: 13.5px; }
.t th { text-align: left; font-size: 12px; color: var(--muted); font-weight: 600; padding: 10px 12px; border-bottom: 1px solid var(--line); }
.t td { padding: 10px 12px; border-bottom: 1px solid var(--line); vertical-align: top; }
.erow { display: flex; gap: 10px; align-items: center; padding: 6px 0; border-bottom: 1px solid var(--line); }
</style>
