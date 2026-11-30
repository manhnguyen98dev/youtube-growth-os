<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../api";
import { fmtTime } from "../format";
import { store } from "../store";
import { num, type Quota } from "../research";

const emit = defineEmits<{ changed: [] }>();
interface Status { global_pause: boolean; database: string; providers: Record<string, unknown> }
interface JobRow { id: number; job_type: string; status: string; workspace_id: number | null; created_at: string; last_error: string | null }
const status = ref<Status | null>(null);
const jobs = ref<JobRow[]>([]);
const err = ref("");
interface Research { data_source: string; api_key: string; quota: Quota; scheduler: { running: boolean; max_concurrent?: number; jobs: { id: string; name: string; next_run_at: string | null; interval_hours: number }[] } }
const research = ref<Research | null>(null);
async function load() {
  try { [status.value, jobs.value, research.value] = await Promise.all([api.get<Status>("/api/system/status"), api.get<JobRow[]>("/api/jobs"), api.get<Research>("/api/research/status")]); }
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
  <p class="sub">Điều khiển toàn hệ thống: tạm dừng khẩn cấp, quota YouTube, lịch cập nhật đối thủ và lịch sử job.</p>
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
  <div v-if="research" class="grid g" style="margin-top:14px">
    <div class="card">
      <h2>Quota YouTube Data API</h2>
      <div class="prov"><b>Nguồn dữ liệu</b><span>{{ research.data_source === "mock" ? "MOCK" : "YouTube Data API v3 (thật)" }} · API key: {{ LABEL[research.api_key] }}</span></div>
      <div class="prov"><b>Hôm nay (giờ Pacific {{ research.quota.quota_day_pacific }})</b><span>{{ num(research.quota.units_used) }} / {{ num(research.quota.units_budget) }} đơn vị · search {{ research.quota.search_calls }}/{{ research.quota.search_budget }}</span></div>
      <div v-for="w in research.quota.workspaces" :key="w.workspace_id" class="prov"><b>{{ w.name }}</b><span>{{ num(w.units) }} / {{ num(w.budget_units) }} đơn vị</span></div>
      <div v-if="research.quota.provider_quota_exhausted" class="error" style="margin-top:8px">Google báo hết quota hôm nay — hệ thống ngừng gọi cho đến nửa đêm giờ Pacific.</div>
    </div>
    <div class="card">
      <h2>Lịch cập nhật đối thủ</h2>
      <div class="muted small">{{ research.scheduler.running ? `Đang chạy · tối đa ${research.scheduler.max_concurrent} job cùng lúc` : "Bộ lập lịch đang tắt" }}</div>
      <div v-for="j in research.scheduler.jobs" :key="j.id" class="prov"><b>{{ store.workspaces.find((w) => `refresh:${w.id}` === j.id)?.name ?? j.name }}</b><span>mỗi {{ j.interval_hours }} giờ · lần tới {{ fmtTime(j.next_run_at) }}</span></div>
    </div>
  </div>
  <div class="card" style="margin-top:14px">
    <h2>Lịch sử job</h2>
    <table v-if="jobs.length"><tbody><tr v-for="j in jobs" :key="j.id"><td>#{{ j.id }}</td><td>{{ j.job_type }}</td><td>{{ j.status }}</td><td>{{ fmtTime(j.created_at) }}</td><td class="muted">{{ j.last_error }}</td></tr></tbody></table>
    <p v-else class="muted">Chưa có job nào.</p>
  </div>
</template>

<style scoped>
.g { grid-template-columns: 1fr 1.4fr; }
.prov { display: flex; justify-content: space-between; gap: 12px; padding: 6px 0; border-bottom: 1px dashed var(--line); font-size: 13px; }
.prov span { color: var(--muted); text-align: right; }
.small { font-size: 12.5px; margin-bottom: 6px; }
@media (max-width: 900px) { .g { grid-template-columns: 1fr; } }
</style>
