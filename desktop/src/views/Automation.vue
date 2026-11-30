<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../api";
import { fmtTime } from "../format";
import { store } from "../store";

const emit = defineEmits<{ changed: [] }>();
interface Status { global_pause: boolean; database: string; providers: Record<string, unknown> }
interface JobRow { id: number; job_type: string; status: string; workspace_id: number | null; created_at: string; last_error: string | null }
const status = ref<Status | null>(null);
const jobs = ref<JobRow[]>([]);
const err = ref("");
async function load() {
  try { [status.value, jobs.value] = await Promise.all([api.get<Status>("/api/system/status"), api.get<JobRow[]>("/api/jobs")]); }
  catch (e) { err.value = (e as Error).message; }
}
onMounted(load);
async function toggle() {
  await api.post(status.value?.global_pause ? "/api/system/resume" : "/api/system/pause");
  await load(); await store.refresh(); emit("changed");
}
const LABEL: Record<string, string> = { configured: "Đã cấu hình", missing: "Chưa có", manual_handoff_only: "Thủ công (không có API)" };
function provText(v: unknown): string {
  if (typeof v === "string") return LABEL[v] ?? v;
  const o = v as { mode: string; oauth_client: string };
  return `chế độ ${o.mode} · OAuth client: ${LABEL[o.oauth_client]} · chưa xác minh với YouTube thật`;
}
</script>

<template>
  <h1>Automation Center</h1>
  <p class="sub">Điều khiển toàn hệ thống. Bộ lập lịch và các job nghiên cứu/sản xuất sẽ được thêm từ Milestone 2.</p>
  <div v-if="err" class="error">{{ err }}</div>
  <div v-if="status" class="grid g">
    <div class="card">
      <h2>Tạm dừng khẩn cấp</h2>
      <p class="muted">Dừng mọi job tải lên/xuất bản (và sau này cả nghiên cứu, AI, sản xuất) mà không xoá công việc đang xếp hàng.</p>
      <button :class="status.global_pause ? 'primary' : 'danger'" @click="toggle">{{ status.global_pause ? "Tiếp tục hệ thống" : "Tạm dừng toàn bộ" }}</button>
    </div>
    <div class="card">
      <h2>Nhà cung cấp</h2>
      <div class="muted small">CSDL: {{ status.database }}</div>
      <div v-for="(v, k) in status.providers" :key="k" class="prov"><b>{{ k }}</b><span>{{ provText(v) }}</span></div>
    </div>
  </div>
  <div class="card" style="margin-top:14px">
    <h2>Lịch sử job</h2>
    <table v-if="jobs.length"><tbody><tr v-for="j in jobs" :key="j.id"><td>#{{ j.id }}</td><td>{{ j.job_type }}</td><td>{{ j.status }}</td><td>{{ fmtTime(j.created_at) }}</td><td class="muted">{{ j.last_error }}</td></tr></tbody></table>
    <p v-else class="muted">Chưa có job nào (bộ lập lịch có từ Milestone 2/8).</p>
  </div>
</template>

<style scoped>
.g { grid-template-columns: 1fr 1.4fr; }
.prov { display: flex; justify-content: space-between; gap: 12px; padding: 6px 0; border-bottom: 1px dashed var(--line); font-size: 13px; }
.prov span { color: var(--muted); text-align: right; }
.small { font-size: 12.5px; margin-bottom: 6px; }
@media (max-width: 900px) { .g { grid-template-columns: 1fr; } }
</style>
