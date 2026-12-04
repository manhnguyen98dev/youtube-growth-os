<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { api, ApiError } from "../api";
import { store } from "../store";
import { slugify, vnd } from "../format";

interface Item {
  workspace: { id: number; name: string; status: string; market_country: string; language: string; content_strategy: string; monthly_ai_budget_vnd: number; daily_youtube_quota_units: number; timezone: string };
  channel: { id: string; title: string; is_mock: boolean } | null;
  awaiting_approval: number; in_production: number; scheduled: number; published: number;
}
const data = ref<{ workspaces: Item[]; totals: Record<string, number> } | null>(null);
const err = ref("");
const router = useRouter();
async function load() {
  try { data.value = await api.get("/api/portfolio/summary"); } catch (e) { err.value = (e as Error).message; }
}
onMounted(load);

// ---- add a channel (workspace)
const showAdd = ref(false);
const saving = ref(false);
const form = ref({ name: "", market_country: "VN", language: "vi", content_strategy: "mixed", description: "" });
const MARKETS: [string, string, string][] = [["VN", "vi", "Việt Nam"], ["US", "en", "Mỹ"], ["GB", "en", "Anh"], ["JP", "ja", "Nhật"],
  ["KR", "ko", "Hàn Quốc"], ["TH", "th", "Thái Lan"], ["ID", "id", "Indonesia"], ["PH", "en", "Philippines"], ["IN", "en", "Ấn Độ"]];
const LANGS: [string, string][] = [["vi", "Tiếng Việt"], ["en", "Tiếng Anh"], ["ja", "Tiếng Nhật"], ["ko", "Tiếng Hàn"], ["th", "Tiếng Thái"], ["id", "Tiếng Indonesia"]];
function onMarket() { const m = MARKETS.find((x) => x[0] === form.value.market_country); if (m) form.value.language = m[1]; }
async function addChannel() {
  if (!form.value.name.trim()) return;
  saving.value = true; err.value = "";
  const body = { ...form.value, name: form.value.name.trim(), description: form.value.description || null,
    timezone: "Asia/Ho_Chi_Minh" };
  let slug = slugify(body.name);
  try {
    let created: { id: number } | null = null;
    for (let i = 0; i < 5; i++) {
      try {
        created = await api.post<{ id: number }>("/api/workspaces", { ...body, slug });
        break;
      } catch (e) {
        if (e instanceof ApiError && e.code === "duplicate_slug" && i < 4) { slug = `${slugify(body.name).slice(0, 54)}-${Math.random().toString(36).slice(2, 6)}`; continue; }
        throw e;
      }
    }
    showAdd.value = false;
    form.value = { name: "", market_country: "VN", language: "vi", content_strategy: "mixed", description: "" };
    await Promise.all([load(), store.refresh()]);
    // straight to the channel page, where the Google sign-in for this channel lives
    if (created?.id) router.push(`/workspaces/${created.id}`);
  } catch (e) { err.value = (e as Error).message; } finally { saving.value = false; }
}
const strategy: Record<string, string> = { shorts: "Shorts", long_form: "Video dài", mixed: "Kết hợp" };
</script>

<template>
  <div class="row" style="justify-content: space-between; align-items: flex-start">
    <div>
      <h1>Portfolio</h1>
      <p class="sub">Tất cả kênh trong một màn hình. Dữ liệu từng kênh được tách biệt hoàn toàn.</p>
    </div>
    <div class="row" style="gap:8px">
      <router-link to="/new-channel" class="btn primary">+ Kênh mới (nghiên cứu trước)</router-link>
      <button @click="showAdd = !showAdd">{{ showAdd ? "Đóng" : "Tạo nhanh" }}</button>
    </div>
  </div>
  <div v-if="showAdd" class="card addcard">
    <h2 style="margin-top:0">Tạo nhanh (đã biết rõ chủ đề)</h2>
    <p class="muted small" style="margin-top:0">Mỗi kênh có dữ liệu riêng: đối thủ, từ khoá, kế hoạch, video. Tạo xong app mở trang của kênh, ở đó bấm <b>Kết nối tài khoản Google</b> để đăng nhập Gmail sở hữu kênh YouTube (cần cho đăng video, số liệu kênh). Tìm đối thủ thì không cần đăng nhập.</p>
    <div class="grid addgrid">
      <label>Tên kênh<input v-model="form.name" placeholder="vd: Mưa Đêm Chill" @keyup.enter="addChannel" /></label>
      <label>Thị trường<select v-model="form.market_country" @change="onMarket"><option v-for="m in MARKETS" :key="m[0]" :value="m[0]">{{ m[2] }}</option></select></label>
      <label>Ngôn ngữ<select v-model="form.language"><option v-for="l in LANGS" :key="l[0]" :value="l[0]">{{ l[1] }}</option></select></label>
      <label>Loại video<select v-model="form.content_strategy"><option value="long_form">Video dài</option><option value="shorts">Shorts</option><option value="mixed">Cả hai</option></select></label>
    </div>
    <label>Mô tả ngắn (không bắt buộc)<input v-model="form.description" placeholder="vd: playlist nhạc chill buồn tiếng Việt, 60–70 phút" /></label>
    <div class="row" style="margin-top:10px">
      <button class="primary" :disabled="!form.name.trim() || saving" @click="addChannel">{{ saving ? "Đang tạo…" : "Tạo kênh" }}</button>
      <span class="muted small">Tiếp theo: Market Explorer → chọn kênh → gõ chủ đề → Tìm đối thủ.</span>
    </div>
  </div>
  <div v-if="err" class="error">{{ err }}</div>
  <template v-if="data">
    <div class="grid totals">
      <div class="card"><div class="muted">Kênh</div><div class="stat">{{ data.totals.workspaces }}</div></div>
      <div class="card"><div class="muted">Đã kết nối YouTube</div><div class="stat">{{ data.totals.connected_channels }}</div></div>
      <router-link to="/approvals" class="card link"><div class="muted">Chờ bạn duyệt</div><div class="stat warn">{{ data.totals.awaiting_approval }}</div></router-link>
      <div class="card"><div class="muted">Đang sản xuất</div><div class="stat">{{ data.totals.in_production }}</div></div>
    </div>
    <div class="grid channels">
      <router-link v-for="it in data.workspaces.filter((x) => x.workspace.status !== 'archived')" :key="it.workspace.id"
        :to="it.workspace.status === 'draft' ? `/new-channel?ws=${it.workspace.id}` : `/workspaces/${it.workspace.id}`" class="card ch link">
        <div class="row" style="justify-content: space-between">
          <h2 style="margin:0">{{ it.workspace.name }}</h2>
          <span class="pill">{{ it.workspace.market_country }} · {{ it.workspace.language }}</span>
        </div>
        <div v-if="it.channel" class="row chan">
          <span class="mono">{{ it.channel.id }}</span>
          <span v-if="it.channel.is_mock" class="pill mock">MOCK</span>
        </div>
        <div v-else-if="it.workspace.status === 'draft'" class="chan"><span class="pill warn">Nháp · đang nghiên cứu</span> <span class="muted small">bấm để tiếp tục</span></div>
        <div v-else class="chan"><span class="pill bad">Chưa đăng nhập Google</span> <span class="muted small">bấm để kết nối</span></div>
        <div class="metrics">
          <div><b>{{ it.awaiting_approval }}</b><span>chờ duyệt</span></div>
          <div><b>{{ it.in_production }}</b><span>sản xuất</span></div>
          <div><b>{{ it.scheduled }}</b><span>đã lên lịch</span></div>
          <div><b>{{ it.published }}</b><span>đã đăng</span></div>
        </div>
        <div class="muted foot">{{ strategy[it.workspace.content_strategy] }} · Ngân sách AI {{ vnd(it.workspace.monthly_ai_budget_vnd) }}/tháng · {{ it.workspace.timezone }}</div>
      </router-link>
    </div>
  </template>
</template>

<style scoped>
.totals { grid-template-columns: repeat(4, 1fr); margin-bottom: 18px; }
.channels { grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); }
.link { text-decoration: none; transition: border-color .15s; }
.link:hover { border-color: var(--muted); }
.stat.warn { color: var(--warn); }
.chan { margin: 8px 0 14px; color: var(--muted); }
.metrics { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; padding: 12px 0; border-top: 1px solid var(--line); border-bottom: 1px solid var(--line); }
.metrics div { display: flex; flex-direction: column; }
.metrics b { font-size: 20px; font-variant-numeric: tabular-nums; }
.metrics span { font-size: 12px; color: var(--muted); }
.addcard { margin-bottom: 18px; }
.addgrid { grid-template-columns: 2fr 1fr 1fr 1fr; gap: 10px; }
.addcard label { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--muted); }
.foot { font-size: 12.5px; margin-top: 10px; }
@media (max-width: 900px) { .totals { grid-template-columns: repeat(2, 1fr); } }
</style>
