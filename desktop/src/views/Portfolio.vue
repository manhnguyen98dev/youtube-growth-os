<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../api";
import { vnd } from "../format";

interface Item {
  workspace: { id: number; name: string; market_country: string; language: string; content_strategy: string; monthly_ai_budget_vnd: number; daily_youtube_quota_units: number; timezone: string };
  channel: { id: string; title: string; is_mock: boolean } | null;
  awaiting_approval: number; in_production: number; scheduled: number; published: number;
}
const data = ref<{ workspaces: Item[]; totals: Record<string, number> } | null>(null);
const err = ref("");
onMounted(async () => {
  try { data.value = await api.get("/api/portfolio/summary"); } catch (e) { err.value = (e as Error).message; }
});
const strategy: Record<string, string> = { shorts: "Shorts", long_form: "Video dài", mixed: "Kết hợp" };
</script>

<template>
  <h1>Portfolio</h1>
  <p class="sub">Tất cả kênh trong một màn hình. Dữ liệu từng kênh được tách biệt hoàn toàn.</p>
  <div v-if="err" class="error">{{ err }}</div>
  <template v-if="data">
    <div class="grid totals">
      <div class="card"><div class="muted">Kênh</div><div class="stat">{{ data.totals.workspaces }}</div></div>
      <div class="card"><div class="muted">Đã kết nối YouTube</div><div class="stat">{{ data.totals.connected_channels }}</div></div>
      <router-link to="/approvals" class="card link"><div class="muted">Chờ bạn duyệt</div><div class="stat warn">{{ data.totals.awaiting_approval }}</div></router-link>
      <div class="card"><div class="muted">Đang sản xuất</div><div class="stat">{{ data.totals.in_production }}</div></div>
    </div>
    <div class="grid channels">
      <router-link v-for="it in data.workspaces" :key="it.workspace.id" :to="`/workspaces/${it.workspace.id}`" class="card ch link">
        <div class="row" style="justify-content: space-between">
          <h2 style="margin:0">{{ it.workspace.name }}</h2>
          <span class="pill">{{ it.workspace.market_country }} · {{ it.workspace.language }}</span>
        </div>
        <div v-if="it.channel" class="row chan">
          <span class="mono">{{ it.channel.id }}</span>
          <span v-if="it.channel.is_mock" class="pill mock">MOCK</span>
        </div>
        <div v-else class="chan"><span class="pill bad">Chưa kết nối kênh</span></div>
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
.foot { font-size: 12.5px; margin-top: 10px; }
@media (max-width: 900px) { .totals { grid-template-columns: repeat(2, 1fr); } }
</style>
