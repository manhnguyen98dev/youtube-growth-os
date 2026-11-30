<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { OPERATOR, api, type Approval, type Workspace } from "../api";
import { STATE_LABEL, VIS_LABEL, fmtTime, shortHash } from "../format";
import { store } from "../store";

const emit = defineEmits<{ changed: [] }>();
const items = ref<Approval[]>([]);
const sel = ref<Approval | null>(null);
const err = ref("");
const msg = ref("");
const confirmChannel = ref("");
const note = ref("");
const busy = ref(false);

async function load(keepId?: number) {
  try {
    items.value = await api.get<Approval[]>("/api/approvals?status=pending");
    sel.value = items.value.find((a) => a.id === keepId) ?? items.value[0] ?? null;
  } catch (e) { err.value = (e as Error).message; }
}
onMounted(() => load());
function choose(a: Approval) { sel.value = a; confirmChannel.value = ""; note.value = ""; err.value = ""; msg.value = ""; }

const ws = computed<Workspace | undefined>(() => store.workspaces.find((w) => w.id === sel.value?.workspace_id));
// Approval requires typing the last 6 characters of the destination channel id — a deliberate check against approving for the wrong channel.
const channelOk = computed(() => !!sel.value && confirmChannel.value.trim() === sel.value.target_channel_id.slice(-6));

async function act(kind: "approve" | "reject" | "request-changes") {
  if (!sel.value) return;
  const a = sel.value;
  busy.value = true; err.value = ""; msg.value = "";
  try {
    const body = kind === "approve"
      ? { workspace_id: a.workspace_id, version_id: a.version.id, content_hash: a.version.content_hash, target_channel_id: a.target_channel_id, note: note.value || null }
      : { workspace_id: a.workspace_id, note: note.value || null };
    await api.post(`/api/approvals/${a.id}/${kind}`, body);
    msg.value = kind === "approve" ? `Đã duyệt v${a.version.version_number} cho ${a.workspace_name}.` : "Đã ghi nhận quyết định.";
    confirmChannel.value = ""; note.value = "";
    await load(); emit("changed");
  } catch (e) { err.value = (e as Error).message; } finally { busy.value = false; }
}
</script>

<template>
  <h1>Hàng chờ duyệt</h1>
  <p class="sub">Không video nào được công khai, lên lịch hay đăng khi chưa có bạn duyệt đúng phiên bản này. Sửa bất kỳ thứ gì sau khi duyệt sẽ làm mất hiệu lực.</p>
  <div v-if="msg" class="okmsg">{{ msg }}</div>
  <div v-if="err" class="error">{{ err }}</div>
  <div v-if="!items.length" class="card muted">Không có gói nào đang chờ duyệt.</div>
  <div v-else class="layout">
    <div class="list">
      <button v-for="a in items" :key="a.id" class="item" :class="{ active: sel?.id === a.id }" @click="choose(a)">
        <div class="muted small">{{ a.workspace_name }}</div>
        <div class="t">{{ a.version.title }}</div>
        <div class="row small"><span class="mono">v{{ a.version.version_number }}</span><span class="muted">{{ fmtTime(a.requested_at) }}</span></div>
      </button>
    </div>

    <div v-if="sel" class="card detail">
      <div class="dest" :class="{ mock: sel.channel_is_mock }">
        <div class="lbl">KÊNH ĐÍCH</div>
        <div class="name">{{ sel.channel_title ?? "⚠ Không khớp kênh đang kết nối" }}</div>
        <div class="row"><span class="mono big">{{ sel.target_channel_id }}</span>
          <span v-if="sel.channel_is_mock" class="pill mock">MOCK</span></div>
        <div class="small">Workspace: <b>{{ sel.workspace_name }}</b></div>
      </div>

      <div class="grid meta">
        <div class="thumb"><span class="muted small">Thumbnail</span><span class="mono small">{{ sel.version.thumbnail_asset_ref ?? "— chưa có —" }}</span></div>
        <div>
          <div class="muted small">Tiêu đề</div>
          <div class="title">{{ sel.version.title }}</div>
          <div class="row" style="margin-top:8px">
            <span class="pill">{{ VIS_LABEL[sel.version.visibility] }}</span>
            <span class="pill">{{ sel.version.scheduled_publish_at ? "Lên lịch " + fmtTime(sel.version.scheduled_publish_at, ws?.timezone) + (ws ? ` (${ws.timezone})` : "") : "Đăng ngay khi bấm xuất bản" }}</span>
            <span v-if="sel.version.synthetic_media_disclosure" class="pill warn">Có khai báo nội dung AI</span>
          </div>
        </div>
      </div>

      <label>Mô tả</label>
      <pre class="desc">{{ sel.version.description || "—" }}</pre>
      <div class="grid two">
        <div><label>Tags</label><div class="row"><span v-for="t in sel.version.tags" :key="t" class="pill">{{ t }}</span><span v-if="!sel.version.tags.length" class="muted">—</span></div></div>
        <div><label>Ngôn ngữ · Danh mục</label>{{ sel.version.language ?? "—" }} · {{ sel.version.category_id ?? "—" }}</div>
      </div>
      <label>Video</label><span class="mono">{{ sel.version.video_asset_ref ?? "—" }}</span>
      <label>Cảnh báo QA</label>
      <div v-if="sel.version.qa_warnings.length"><div v-for="w in sel.version.qa_warnings" :key="w" class="warnline">⚠ {{ w }}</div></div>
      <div v-else class="muted">Không có cảnh báo.</div>
      <template v-if="sel.version.evidence_links.length">
        <label>Bằng chứng</label>
        <div v-for="l in sel.version.evidence_links" :key="l" class="small"><a :href="l" target="_blank" rel="noopener">{{ l }}</a></div>
      </template>

      <div class="revision">
        <span>Phiên bản <b>v{{ sel.version.version_number }}</b></span>
        <span class="mono" :title="sel.version.content_hash">hash {{ shortHash(sel.version.content_hash) }}</span>
        <span class="muted">trạng thái: {{ STATE_LABEL[sel.package_state] }}</span>
      </div>

      <label>Ghi chú (tuỳ chọn)</label>
      <input v-model="note" placeholder="Lý do / yêu cầu sửa…" />
      <label>Gõ 6 ký tự cuối của ID kênh đích để xác nhận duyệt: <span class="mono">…{{ sel.target_channel_id.slice(-6) }}</span></label>
      <input v-model="confirmChannel" class="mono" maxlength="6" placeholder="______" />
      <div class="row" style="margin-top:14px">
        <button class="primary" :disabled="!channelOk || busy || !sel.is_current_version" @click="act('approve')">Duyệt đúng phiên bản này (với tư cách {{ OPERATOR }})</button>
        <button :disabled="busy" @click="act('request-changes')">Yêu cầu sửa</button>
        <button class="danger" :disabled="busy" @click="act('reject')">Từ chối</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.layout { display: grid; grid-template-columns: 280px 1fr; gap: 14px; align-items: start; }
.list { display: flex; flex-direction: column; gap: 8px; }
.item { text-align: left; background: var(--surface); padding: 12px; border-radius: var(--radius); }
.item.active { border-color: var(--text); box-shadow: inset 3px 0 0 var(--accent); }
.t { font-weight: 600; margin: 2px 0 6px; }
.small { font-size: 12.5px; }
.dest { border: 2px solid var(--accent); background: var(--accent-soft); border-radius: var(--radius); padding: 14px 16px; margin-bottom: 16px; }
.dest .lbl { font-size: 11px; letter-spacing: .08em; font-weight: 700; color: var(--accent); }
.dest .name { font-size: 20px; font-weight: 700; margin: 2px 0; }
.mono.big { font-size: 14px; }
.meta { grid-template-columns: 200px 1fr; }
.thumb { aspect-ratio: 16/9; background: var(--surface-2); border: 1px dashed var(--line); border-radius: 8px; display: flex; flex-direction: column; justify-content: center; align-items: center; gap: 4px; padding: 6px; text-align: center; word-break: break-all; }
.title { font-size: 18px; font-weight: 650; }
.desc { white-space: pre-wrap; font: inherit; background: var(--surface-2); padding: 10px 12px; border-radius: 8px; margin: 0; }
.two { grid-template-columns: 1fr 1fr; }
.warnline { color: var(--warn); }
.revision { display: flex; gap: 16px; padding: 10px 12px; margin-top: 16px; background: var(--surface-2); border-radius: 8px; flex-wrap: wrap; }
.okmsg { background: var(--ok-soft); color: var(--ok); padding: 10px 14px; border-radius: 8px; margin-bottom: 14px; }
@media (max-width: 900px) { .layout, .meta, .two { grid-template-columns: 1fr; } }
</style>
