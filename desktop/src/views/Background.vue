<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api, IS_DESKTOP } from "../api";

interface Tg { token_configured: boolean; chat_id_configured: boolean; chat_id_hint: string | null; prefs: { daily_report: boolean; events: boolean; report_time: string | null }; note: string }
interface Job { id: string; name: string; next_run_at: string | null }
interface Backup { file: string; bytes: number; created_at: string }

const tg = ref<Tg | null>(null);
const jobs = ref<Job[]>([]);
const running = ref(false);
const backups = ref<Backup[]>([]);
const backupDir = ref("");
const report = ref("");
const autostart = ref<boolean | null>(null);
const err = ref(""); const info = ref(""); const busy = ref("");
const time = ref("07:00");

async function load() {
  try {
    tg.value = await api.get<Tg>("/api/notifications/telegram");
    time.value = tg.value.prefs.report_time ?? "07:00";
    const bg = await api.get<{ running: boolean; jobs: Job[] }>("/api/system/background");
    running.value = bg.running; jobs.value = bg.jobs;
    const b = await api.get<{ items: Backup[]; dir: string }>("/api/backups");
    backups.value = b.items; backupDir.value = b.dir;
    report.value = (await api.get<{ text: string }>("/api/reports/daily/preview")).text;
    if (IS_DESKTOP) {
      const { invoke } = await import("@tauri-apps/api/core");
      autostart.value = await invoke<boolean>("autostart_get");
    }
  } catch (e) { err.value = (e as Error).message; }
}
onMounted(load);

async function act(label: string, fn: () => Promise<unknown>) {
  busy.value = label; err.value = ""; info.value = "";
  try { await fn(); } catch (e) { err.value = (e as Error).message; } finally { busy.value = ""; }
}
const detect = () => act("detect", async () => { const r = await api.post<{ name: string }>("/api/notifications/telegram/detect-chat"); info.value = `Đã tìm thấy chat của ${r.name}.`; await load(); });
const testMsg = () => act("test", async () => { const r = await api.post<{ message: string }>("/api/notifications/telegram/test"); info.value = r.message; });
const sendReport = () => act("send", async () => { const r = await api.post<{ sent: boolean }>("/api/reports/daily/send"); info.value = r.sent ? "Đã gửi báo cáo vào Telegram." : "Chưa đủ cấu hình Telegram."; });
const setPref = (body: Record<string, unknown>) => act("pref", async () => { await api.put("/api/notifications/prefs", body); info.value = "Đã lưu."; await load(); });
const backupNow = () => act("backup", async () => { const r = await api.post<{ status: string; file?: string; reason?: string }>("/api/backups"); info.value = r.file ? `Đã sao lưu: ${r.file}` : (r.reason ?? ""); await load(); });
const toggleAuto = () => act("auto", async () => {
  const { invoke } = await import("@tauri-apps/api/core");
  autostart.value = await invoke<boolean>("autostart_set", { enabled: !autostart.value });
});
const when = (s: string | null) => s ? new Date(s).toLocaleString("vi-VN", { weekday: "short", hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit" }) : "—";
const mb = (n: number) => `${(n / 1024 / 1024).toFixed(1)} MB`;
// report text is Telegram HTML (<b> only, everything else escaped server-side)
const reportHtml = () => report.value.replace(/\n/g, "<br>");
</script>

<template>
  <h1>Thông báo & chạy nền</h1>
  <p class="sub">App vẫn chạy ở khay hệ thống khi bạn đóng cửa sổ, để tự gửi báo cáo, cập nhật số liệu và sao lưu. Không có gì được đăng công khai khi chưa có bạn duyệt.</p>
  <div v-if="err" class="error">{{ err }}</div>
  <div v-if="info" class="info">{{ info }}</div>

  <div class="grid">
    <div class="card">
      <h2>Telegram</h2>
      <p class="muted small">{{ tg?.note }}</p>
      <ol class="steps small">
        <li :class="{ done: tg?.token_configured }">Tạo bot với <b>@BotFather</b> trong Telegram, rồi dán bot token vào <router-link to="/settings">Cài đặt</router-link>.
          <span v-if="tg?.token_configured" class="pill ok">đã có token</span></li>
        <li :class="{ done: tg?.chat_id_configured }">Mở bot vừa tạo, bấm <b>Start</b>, rồi bấm:
          <button :disabled="!tg?.token_configured || !!busy" @click="detect">{{ busy === "detect" ? "Đang tìm…" : "Tìm chat của tôi" }}</button>
          <span v-if="tg?.chat_id_configured" class="pill ok">chat {{ tg?.chat_id_hint }}</span></li>
        <li>Gửi thử: <button :disabled="!tg?.chat_id_configured || !!busy" @click="testMsg">Gửi tin thử</button></li>
      </ol>
      <div v-if="tg" class="prefs">
        <label><input type="checkbox" :checked="tg.prefs.daily_report" @change="setPref({ daily_report: !tg.prefs.daily_report })" /> Báo cáo mỗi ngày lúc</label>
        <input v-model="time" type="time" style="width:110px" @change="setPref({ report_time: time })" />
        <label><input type="checkbox" :checked="tg.prefs.events" @change="setPref({ events: !tg.prefs.events })" /> Báo ngay khi có video chờ duyệt, tải lên xong hoặc lỗi</label>
      </div>
    </div>

    <div class="card">
      <h2>Báo cáo hôm nay (xem trước)</h2>
      <div class="report small" v-html="reportHtml()"></div>
      <button :disabled="!tg?.chat_id_configured || !!busy" @click="sendReport">Gửi báo cáo này vào Telegram</button>
    </div>

    <div class="card">
      <h2>Việc chạy nền <span class="pill" :class="running ? 'ok' : ''">{{ running ? "đang chạy" : "đang tắt" }}</span></h2>
      <table class="small">
        <tr v-for="j in jobs" :key="j.id"><td>{{ j.name }}</td><td class="muted nowrap">lần tới: {{ when(j.next_run_at) }}</td></tr>
      </table>
      <p class="tiny muted">Tạm dừng tất cả ở Automation Center hoặc từ biểu tượng ở khay hệ thống.</p>
      <div v-if="IS_DESKTOP" class="row" style="margin-top:8px">
        <label><input type="checkbox" :checked="!!autostart" :disabled="!!busy" @change="toggleAuto" /> Tự chạy cùng Windows (ẩn ở khay hệ thống)</label>
      </div>
    </div>

    <div class="card">
      <h2>Sao lưu</h2>
      <p class="tiny muted">Mỗi đêm lúc 3:00 và trước mỗi lần cập nhật app. Giữ 7 bản gần nhất tại {{ backupDir }}. Key và mật khẩu không nằm trong bản sao lưu.</p>
      <table class="small">
        <tr v-for="b in backups" :key="b.file"><td>{{ b.file }}</td><td class="muted">{{ mb(b.bytes) }}</td><td class="muted nowrap">{{ when(b.created_at) }}</td></tr>
        <tr v-if="!backups.length"><td class="muted">Chưa có bản sao lưu nào</td></tr>
      </table>
      <button :disabled="!!busy" @click="backupNow">{{ busy === "backup" ? "Đang sao lưu…" : "Sao lưu ngay" }}</button>
    </div>
  </div>
</template>

<style scoped>
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.info { background: var(--ok-soft); color: var(--ok); padding: 10px 14px; border-radius: 8px; margin-bottom: 12px; }
.small { font-size: 12.5px; } .tiny { font-size: 11.5px; }
.steps { padding-left: 18px; line-height: 2.1; }
.steps li.done { color: var(--ok); }
.prefs label, .row label { display: inline-flex; align-items: center; gap: 6px; margin: 0; font-size: 12.5px; color: inherit; white-space: nowrap; }
input[type=checkbox] { width: auto; flex: none; }
.prefs { display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center; border-top: 1px dashed var(--line); padding-top: 10px; }
.report { background: #f6f7f9; border-radius: 8px; padding: 10px 12px; margin-bottom: 10px; line-height: 1.55; max-height: 320px; overflow: auto; }
table { width: 100%; border-collapse: collapse; margin-bottom: 8px; } td { padding: 4px 0; border-top: 1px dashed var(--line); }
.nowrap { white-space: nowrap; text-align: right; }
@media (max-width: 1100px) { .grid { grid-template-columns: 1fr; } }
</style>
