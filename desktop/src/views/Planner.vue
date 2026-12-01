<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { api } from "../api";
import WorkspacePicker from "../components/WorkspacePicker.vue";
import { researchState } from "../research";

interface Item {
  idea_id: number; title: string; format: string; pillar: string | null; planned_for: string | null; is_experiment: boolean;
  project_id: number | null; project_status: string | null; progress: { done: number; total: number; waiting: string[]; failed: string[] } | null;
}
const router = useRouter();
const wsId = computed(() => researchState.workspaceId);
const items = ref<Item[]>([]);
const err = ref(""); const info = ref(""); const busy = ref("");
const start = ref(new Date(Date.now() + 86400000).toISOString().slice(0, 10));

async function load() {
  if (!wsId.value) return;
  try { items.value = (await api.get<{ items: Item[] }>(`/api/workspaces/${wsId.value}/planner`)).items; }
  catch (e) { err.value = (e as Error).message; }
}
watch(wsId, load, { immediate: true });

async function act(label: string, fn: () => Promise<unknown>) {
  busy.value = label; err.value = ""; info.value = "";
  try { await fn(); } catch (e) { err.value = (e as Error).message; } finally { busy.value = ""; }
}
const schedule = () => act("sch", async () => {
  const r = await api.post<{ assigned: number; cadence: Record<string, number> }>(`/api/workspaces/${wsId.value}/planner/schedule`, { start: start.value });
  info.value = r.assigned ? `Đã xếp lịch cho ${r.assigned} ý tưởng theo nhịp ${r.cadence.long_form_candidate} video dài và ${r.cadence.short_candidate} Shorts mỗi tuần.` : "Mọi ý tưởng đã chọn đều đã có lịch.";
  await load();
});
const setDate = (i: Item, d: string) => act("d", async () => {
  await api.patch(`/api/workspaces/${wsId.value}/content-ideas/${i.idea_id}`, d ? { planned_for: d } : { clear_planned: true });
  await load();
});
const produce = (i: Item) => act(`p${i.idea_id}`, async () => {
  const p = await api.post<{ id: number }>(`/api/workspaces/${wsId.value}/content-ideas/${i.idea_id}/produce`);
  router.push({ path: "/production", query: { project: String(p.id) } });
});

const weeks = computed(() => {
  const m = new Map<string, Item[]>();
  for (const i of items.value) {
    let k = "Chưa xếp lịch";
    if (i.planned_for) {
      const d = new Date(i.planned_for + "T00:00:00");
      const mon = new Date(d); mon.setDate(d.getDate() - ((d.getDay() + 6) % 7));
      k = `Tuần từ ${mon.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit", year: "numeric" })}`;
    }
    m.set(k, [...(m.get(k) ?? []), i]);
  }
  return [...m.entries()].sort((a, b) => (a[0] === "Chưa xếp lịch" ? 1 : b[0] === "Chưa xếp lịch" ? -1 : 0));
});
const ST: Record<string, [string, string]> = {
  in_production: ["Đang sản xuất", ""], waiting_manual: ["Chờ bạn làm", "warn"], qa_failed: ["QA chưa đạt", "bad"],
  ready_for_approval: ["Sẵn sàng gửi duyệt", "ok"], submitted: ["Đã vào hàng chờ duyệt", "ok"],
};
const day = (d: string) => new Date(d + "T00:00:00").toLocaleDateString("vi-VN", { weekday: "short", day: "2-digit", month: "2-digit" });
</script>

<template>
  <h1>Content Planner</h1>
  <p class="sub">Lịch đăng cho các ý tưởng bạn đã chọn ở Channel Launch Studio. Xếp lịch theo nhịp của kế hoạch kênh, rồi đưa từng ý tưởng vào sản xuất.</p>
  <WorkspacePicker />
  <div v-if="err" class="error">{{ err }}</div>
  <div v-if="info" class="info">{{ info }}</div>

  <div class="card row bar">
    <div class="row"><span class="small muted">Bắt đầu từ</span><input type="date" v-model="start" style="width:auto" />
      <button class="primary" :disabled="!!busy || !items.length" @click="schedule">Xếp lịch tự động</button></div>
    <span class="small muted">{{ items.length }} ý tưởng đã chọn · {{ items.filter((i) => i.project_id).length }} đang/đã sản xuất</span>
  </div>

  <div v-if="!items.length" class="card muted">Chưa có ý tưởng nào được chọn. Vào Channel Launch Studio, tab “30 ý tưởng đầu tiên”, bấm “Chọn” cho các ý tưởng bạn muốn làm.</div>

  <div v-for="[wk, rows] in weeks" :key="wk" class="card wk">
    <h2>{{ wk }}</h2>
    <div v-for="i in rows" :key="i.idea_id" class="it">
      <div class="dt">
        <input type="date" :value="i.planned_for ?? ''" @change="setDate(i, ($event.target as HTMLInputElement).value)" />
        <div class="tiny muted" v-if="i.planned_for">{{ day(i.planned_for) }}</div>
      </div>
      <div class="ti">
        <b>{{ i.title }}</b>
        <div class="tiny muted">{{ i.format === "short_candidate" ? "Shorts" : "Video dài" }} · {{ i.pillar ?? "Ngoài trụ cột" }} · {{ i.is_experiment ? "thử nghiệm" : "mô thức đã chứng minh" }}</div>
      </div>
      <div class="st">
        <template v-if="i.project_id">
          <span :class="['pill', ST[i.project_status!]?.[1]]">{{ ST[i.project_status!]?.[0] ?? i.project_status }}</span>
          <div class="bar2"><i :style="{ width: `${(100 * i.progress!.done) / i.progress!.total}%` }"></i></div>
          <div class="tiny muted">{{ i.progress!.done }}/{{ i.progress!.total }} bước</div>
        </template>
      </div>
      <div>
        <router-link v-if="i.project_id" :to="{ path: '/production', query: { project: String(i.project_id) } }"><button>Mở dự án</button></router-link>
        <button v-else class="primary" :disabled="!!busy" @click="produce(i)">{{ busy === `p${i.idea_id}` ? "Đang tạo…" : "Bắt đầu sản xuất" }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.bar { justify-content: space-between; margin-bottom: 14px; }
.info { background: var(--ok-soft); color: var(--ok); padding: 10px 14px; border-radius: 8px; margin-bottom: 12px; }
.small { font-size: 12.5px; } .tiny { font-size: 11.5px; }
.wk { margin-bottom: 12px; }
.it { display: grid; grid-template-columns: 150px 1fr 170px 150px; gap: 12px; align-items: center; padding: 9px 0; border-top: 1px dashed var(--line); }
.it:first-of-type { border-top: 0; }
.dt input { width: 140px; }
.bar2 { height: 6px; background: var(--surface-2); border-radius: 9px; overflow: hidden; margin: 5px 0 2px; }
.bar2 i { display: block; height: 100%; background: var(--ok); }
a button { width: 100%; }
.it button { width: 100%; }
</style>
