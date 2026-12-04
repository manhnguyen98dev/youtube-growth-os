<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { api, type DeviceFlow, type EventRow, type MockAccount, type Package, type PubJob, type Workspace } from "../api";
import AccountProfile from "../components/AccountProfile.vue";
import { STATE_LABEL, STATE_TONE, VIS_LABEL, fmtTime, shortHash, vnd } from "../format";

const props = defineProps<{ id: number }>();
const emit = defineEmits<{ changed: [] }>();
const ws = ref<Workspace | null>(null);
const pkgs = ref<Package[]>([]);
const events = ref<EventRow[]>([]);
const accounts = ref<MockAccount[]>([]);
const jobs = ref<PubJob[]>([]);
const mode = ref<{ mode: string; client_configured: boolean }>({ mode: "mock", client_configured: false });
const flow = ref<DeviceFlow | null>(null);
const progress = ref<Record<number, { sent?: number; total?: number; phase: string }>>({});
let flowTimer: number | undefined;
const err = ref("");
const pick = ref({ account: "", channel: "" });
const form = ref({ working_title: "", title: "", description: "", visibility: "private", scheduled: "", format: "long_form_candidate" });
const showForm = ref(false);

async function load() {
  err.value = "";
  try {
    [ws.value, pkgs.value, events.value, accounts.value, jobs.value, mode.value] = await Promise.all([
      api.get<Workspace>(`/api/workspaces/${props.id}`),
      api.get<Package[]>(`/api/workspaces/${props.id}/packages`),
      api.get<EventRow[]>(`/api/workspaces/${props.id}/events?limit=30`),
      api.get<MockAccount[]>("/api/integrations/youtube/accounts"),
      api.get<PubJob[]>(`/api/workspaces/${props.id}/publishing-jobs`),
      api.get<{ mode: string; client_configured: boolean }>("/api/integrations/youtube/oauth/status"),
    ]);
  } catch (e) { err.value = (e as Error).message; }
}
watch(() => props.id, load, { immediate: true });

async function run(fn: () => Promise<unknown>) {
  err.value = "";
  try { await fn(); await load(); emit("changed"); } catch (e) { err.value = (e as Error).message; }
}
const channelsForAccount = computed(() => accounts.value.find((a) => a.subject === pick.value.account)?.channels ?? []);
const connect = () => run(() => api.post(`/api/workspaces/${props.id}/connect-youtube`, { account_subject: pick.value.account, channel_id: pick.value.channel }));
const disconnect = () => { if (confirm("Ngắt kết nối kênh? Mọi gói đã duyệt sẽ không thể tải lên cho đến khi kết nối lại đúng kênh.")) run(() => api.del(`/api/workspaces/${props.id}/connect-youtube`)); };

async function createPackage() {
  await run(async () => {
    const f = form.value;
    const p = await api.post<Package>(`/api/workspaces/${props.id}/packages`, { working_title: f.working_title || f.title, content_format: f.format });
    await api.post(`/api/workspaces/${props.id}/packages/${p.id}/versions`, {
      title: f.title, description: f.description, visibility: f.visibility,
      scheduled_publish_at: f.scheduled ? new Date(f.scheduled).toISOString() : null,
    });
    showForm.value = false;
    form.value = { working_title: "", title: "", description: "", visibility: "private", scheduled: "", format: "long_form_candidate" };
  });
}
const qa = (p: Package, passed: boolean) => run(() => api.post(`/api/workspaces/${props.id}/packages/${p.id}/qa`, { passed, warnings: passed ? [] : ["Đánh dấu thủ công: QA chưa đạt"] }));
const submit = (p: Package) => run(() => api.post(`/api/workspaces/${props.id}/packages/${p.id}/submit`));
const upload = (p: Package) => {
  const t = window.setInterval(async () => {
    try { progress.value[p.id] = await api.get(`/api/workspaces/${props.id}/packages/${p.id}/upload-progress`); } catch { /* ignore */ }
  }, 700);
  progress.value[p.id] = { phase: "uploading" };
  return run(() => api.post(`/api/workspaces/${props.id}/packages/${p.id}/upload-private`)).finally(() => { clearInterval(t); delete progress.value[p.id]; });
};
const lastJobs = (p: Package) => jobs.value.filter((j) => j.package_id === p.id && j.version_id === p.current_version?.id).slice(0, 2);
const pct = (p: Package) => { const g = progress.value[p.id]; return g?.total ? Math.round((100 * (g.sent ?? 0)) / g.total) : 0; };
const startGoogle = () => run(async () => {
  flow.value = await api.post<DeviceFlow>("/api/integrations/youtube/oauth/device");
  window.open(flow.value.verification_url, "_blank");
  clearInterval(flowTimer);
  flowTimer = window.setInterval(async () => {
    if (!flow.value) return;
    try {
      flow.value = await api.get<DeviceFlow>(`/api/integrations/youtube/oauth/device/${flow.value.flow_id}`);
      if (flow.value.status !== "pending") { clearInterval(flowTimer); await load(); }
    } catch (e) { clearInterval(flowTimer); err.value = (e as Error).message; }
  }, 3000);
});
onBeforeUnmount(() => clearInterval(flowTimer));
const JOB: Record<string, string> = { upload_private: "Tải lên riêng tư", schedule: "Hẹn giờ đăng", publish: "Xuất bản" };
const publish = (p: Package) => { if (confirm(`Áp dụng chế độ hiển thị/lịch ĐÃ DUYỆT cho "${p.current_version?.title}" trên kênh ${ws.value?.authorization?.youtube_channel_id}?`)) run(() => api.post(`/api/publishing/${p.id}/schedule`, { workspace_id: props.id })); };
const toProduction = (p: Package) => run(() => api.post(`/api/workspaces/${props.id}/packages/${p.id}/transition`, { to_state: "production_in_progress" }));
const cancel = (p: Package) => { if (confirm("Huỷ gói video này?")) run(() => api.post(`/api/workspaces/${props.id}/packages/${p.id}/transition`, { to_state: "cancelled" })); };
const ev = (e: EventRow) => e.to_state ? `${STATE_LABEL[e.from_state ?? ""] ?? "—"} → ${STATE_LABEL[e.to_state]}` : e.event_type;
</script>

<template>
  <div v-if="err" class="error">{{ err }}</div>
  <template v-if="ws">
    <div class="row" style="justify-content: space-between; align-items: flex-start">
      <div>
        <h1>{{ ws.name }}</h1>
        <p class="sub">{{ ws.description }}</p>
      </div>
      <button class="primary" @click="showForm = !showForm" :disabled="!ws.authorization">+ Gói video mới</button>
    </div>

    <div class="grid top">
      <div class="card">
        <h2>Kênh YouTube đích</h2>
        <template v-if="ws.authorization">
          <div class="dest">{{ ws.authorization.channel_title }}</div>
          <div class="row"><span class="mono">{{ ws.authorization.youtube_channel_id }}</span>
            <span v-if="ws.authorization.is_mock" class="pill mock">MOCK — không phải kênh thật</span></div>
          <div class="muted small">Xác minh lúc {{ fmtTime(ws.authorization.verified_at, ws.timezone) }}</div>
          <button class="danger" style="margin-top:12px" @click="disconnect">Ngắt kết nối</button>
        </template>
        <template v-else>
          <p class="muted">Chọn tài khoản đã uỷ quyền, rồi chọn <b>đúng kênh</b> (một tài khoản Google có thể sở hữu nhiều kênh).</p>
          <label>Tài khoản</label>
          <select v-model="pick.account" @change="pick.channel = ''">
            <option value="" disabled>Chọn tài khoản…</option>
            <option v-for="a in accounts" :key="a.subject" :value="a.subject">{{ a.label }}</option>
          </select>
          <label>Kênh</label>
          <select v-model="pick.channel" :disabled="!pick.account">
            <option value="" disabled>Chọn kênh…</option>
            <option v-for="c in channelsForAccount" :key="c.channel_id" :value="c.channel_id">{{ c.title }} ({{ c.channel_id }})</option>
          </select>
          <button class="primary" style="margin-top:12px" :disabled="!pick.channel" @click="connect">Kết nối kênh này</button>
          <p v-if="mode.mode === 'mock'" class="muted small">Chưa có Google OAuth Client trong Cài đặt nên đang dùng tài khoản MOCK để thử.</p>
          <div v-else class="gbox">
            <button @click="startGoogle" :disabled="flow?.status === 'pending'">+ Kết nối tài khoản Google</button>
            <div v-if="flow?.status === 'pending'" class="code">
              <div class="small">Mở <a :href="flow.verification_url" target="_blank">{{ flow.verification_url }}</a> trên điện thoại hoặc máy tính, nhập mã:</div>
              <div class="ucode mono">{{ flow.user_code }}</div>
              <div class="muted small">Đăng nhập Gmail sở hữu kênh, chọn đúng kênh (nếu có nhiều kênh) và cho phép quyền YouTube. App tự cập nhật khi xong.</div>
            </div>
            <div v-else-if="flow?.status === 'connected'" class="small okT">✓ Đã kết nối {{ flow.email }}. Chọn tài khoản và kênh ở trên.</div>
            <div v-else-if="flow" class="small error">{{ flow.error || (flow.status === 'expired' ? 'Mã đã hết hạn, bấm kết nối lại.' : flow.status) }}</div>
            <div v-for="a in accounts.filter((x) => x.error)" :key="a.subject" class="small warn">⚠ {{ a.label }}: {{ a.error }}</div>
          </div>
        </template>
      </div>
      <div class="card">
        <h2>Cấu hình kênh</h2>
        <dl>
          <dt>Thị trường</dt><dd>{{ ws.market_country }} · {{ ws.language }}</dd>
          <dt>Múi giờ</dt><dd>{{ ws.timezone }}</dd>
          <dt>Chiến lược</dt><dd>{{ ws.content_strategy }}</dd>
          <dt>Ưu tiên</dt><dd>{{ ws.priority }}</dd>
          <dt>Quota YouTube/ngày</dt><dd>{{ ws.daily_youtube_quota_units }} units</dd>
          <dt>Ngân sách AI/tháng</dt><dd>{{ vnd(ws.monthly_ai_budget_vnd) }}</dd>
        </dl>
      </div>
    </div>
    <AccountProfile :ws-id="ws.id" style="margin-top:14px" />

    <div v-if="showForm" class="card" style="margin-top:14px">
      <h2>Gói video mới (phiên bản 1)</h2>
      <div class="grid two">
        <div><label>Tiêu đề YouTube (tối đa 100 ký tự)</label><input v-model="form.title" maxlength="100" /></div>
        <div><label>Định dạng</label><select v-model="form.format"><option value="long_form_candidate">Video dài (ứng viên)</option><option value="short_candidate">Shorts (ứng viên)</option></select></div>
      </div>
      <label>Mô tả</label><textarea v-model="form.description" rows="3"></textarea>
      <div class="grid two">
        <div><label>Chế độ hiển thị sau khi duyệt</label><select v-model="form.visibility"><option value="private">Riêng tư</option><option value="unlisted">Không công khai</option><option value="public">Công khai</option></select></div>
        <div><label>Lịch đăng (giờ máy bạn, tuỳ chọn)</label><input type="datetime-local" v-model="form.scheduled" /></div>
      </div>
      <div class="row" style="margin-top:12px"><button class="primary" :disabled="!form.title" @click="createPackage">Tạo</button><button @click="showForm = false">Huỷ</button></div>
    </div>

    <div class="card" style="margin-top:14px">
      <h2>Gói video</h2>
      <table v-if="pkgs.length">
        <thead><tr><th>Video</th><th>Trạng thái</th><th>Phiên bản</th><th>Hiển thị</th><th></th></tr></thead>
        <tbody>
          <tr v-for="p in pkgs" :key="p.id">
            <td><b>{{ p.current_version?.title ?? p.working_title }}</b>
              <div class="muted small">{{ p.content_format === 'short_candidate' ? 'Shorts (ứng viên)' : 'Video dài (ứng viên)' }}</div>
              <div v-for="w in p.current_version?.qa_warnings ?? []" :key="w" class="small warn">⚠ {{ w }}</div>
              <div v-if="progress[p.id]" class="small">
                <div class="bar2"><i :style="{ width: `${pct(p)}%` }"></i></div>
                {{ progress[p.id].phase === 'verifying' ? 'Đang đặt thumbnail và đọc lại từ YouTube…' : `Đang tải lên ${pct(p)}%` }}
              </div>
              <div v-for="j in lastJobs(p)" :key="j.id" class="small job" :class="j.status === 'succeeded' ? '' : 'warn'">
                {{ JOB[j.action] ?? j.action }}: {{ j.status === 'succeeded' ? '✓' : j.status }}
                <a v-if="j.youtube_video_id && !j.is_mock" :href="`https://studio.youtube.com/video/${j.youtube_video_id}/edit`" target="_blank">mở trong YouTube Studio</a>
                <span v-else-if="j.youtube_video_id" class="mono">{{ j.youtube_video_id }} (mock)</span>
                <div v-if="j.error" class="muted">{{ j.error }}</div>
              </div></td>
            <td><span class="pill" :class="STATE_TONE[p.state]">{{ STATE_LABEL[p.state] }}</span></td>
            <td class="mono">{{ p.current_version ? `v${p.current_version.version_number} · ${shortHash(p.current_version.content_hash)}` : '—' }}</td>
            <td>{{ p.current_version ? VIS_LABEL[p.current_version.visibility] : '—' }}
              <div v-if="p.current_version?.scheduled_publish_at" class="muted small">{{ fmtTime(p.current_version.scheduled_publish_at, ws.timezone) }}</div></td>
            <td class="actions">
              <template v-if="p.state === 'production_in_progress'">
                <button @click="qa(p, true)" title="Thay thế tạm cho QA engine (M5)">QA đạt</button>
                <button @click="qa(p, false)">QA lỗi</button></template>
              <button v-if="p.state === 'qa_passed'" class="primary" @click="submit(p)">Gửi duyệt</button>
              <router-link v-if="p.state === 'awaiting_approval'" to="/approvals"><button>Mở hàng chờ</button></router-link>
              <button v-if="['approved','upload_failed'].includes(p.state)" class="primary" @click="upload(p)">Tải lên riêng tư</button>
              <button v-if="p.state === 'uploaded_private'" class="primary" @click="publish(p)">{{ p.current_version?.scheduled_publish_at ? 'Lên lịch' : 'Xuất bản' }} theo bản đã duyệt</button>
              <button v-if="['qa_failed','rejected','changes_requested','approval_expired'].includes(p.state)" @click="toProduction(p)">Sản xuất lại</button>
              <button v-if="!['cancelled','verified','published','scheduled','uploading_private'].includes(p.state)" class="danger" @click="cancel(p)">Huỷ</button>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-else class="muted">Chưa có gói video nào.</p>
    </div>

    <div class="card" style="margin-top:14px">
      <h2>Nhật ký kiểm toán</h2>
      <div v-for="e in events" :key="e.id" class="evt">
        <span class="muted mono">{{ fmtTime(e.created_at, ws.timezone) }}</span>
        <span>#{{ e.package_id }} · {{ ev(e) }}</span>
        <span class="muted">bởi {{ e.actor }}</span>
        <span v-if="e.note" class="muted">— {{ e.note }}</span>
      </div>
    </div>
  </template>
</template>

<style scoped>
.top { grid-template-columns: 1.3fr 1fr; }
.two { grid-template-columns: 1fr 1fr; }
.dest { font-size: 18px; font-weight: 650; margin-bottom: 4px; }
.small { font-size: 12.5px; }
.warn { color: var(--warn); }
dl { display: grid; grid-template-columns: auto 1fr; gap: 6px 16px; margin: 0; }
dt { color: var(--muted); } dd { margin: 0; }
.actions { display: flex; gap: 6px; flex-wrap: wrap; justify-content: flex-end; }
.actions button { padding: 5px 10px; font-size: 13px; }
.gbox { margin-top: 12px; padding-top: 10px; border-top: 1px dashed var(--line); }
.code { margin-top: 10px; padding: 12px; background: var(--surface-2); border-radius: 8px; }
.ucode { font-size: 26px; font-weight: 700; letter-spacing: 3px; margin: 6px 0; }
.okT { color: var(--ok); margin-top: 8px; }
.job { margin-top: 4px; }
.bar2 { height: 6px; background: var(--surface-2); border-radius: 9px; overflow: hidden; margin: 5px 0 2px; max-width: 260px; }
.bar2 i { display: block; height: 100%; background: var(--ok); transition: width .5s; }
.evt { display: flex; gap: 10px; padding: 6px 0; border-bottom: 1px dashed var(--line); font-size: 13px; flex-wrap: wrap; }
@media (max-width: 900px) { .top, .two { grid-template-columns: 1fr; } }
</style>
