<script setup lang="ts">
import { onMounted } from "vue";
import { store } from "./store";
import UpdateBanner from "./components/UpdateBanner.vue";
import { appVersion } from "./version";

const version = appVersion();

const soon: string[][] = [];
onMounted(() => { store.refresh(); setInterval(() => store.refresh(), 15000); });
</script>

<template>
  <div class="shell">
    <aside class="side">
      <div class="brand"><span class="logo">▶</span> Growth OS</div>
      <nav>
        <router-link to="/" class="nav">Portfolio</router-link>
        <router-link to="/approvals" class="nav">Hàng chờ duyệt
          <span v-if="store.pendingApprovals" class="badge">{{ store.pendingApprovals }}</span></router-link>
        <router-link to="/automation" class="nav">Automation Center</router-link>
        <router-link to="/background" class="nav">Thông báo & chạy nền</router-link>
        <router-link to="/accounts" class="nav">Tài khoản & email</router-link>
        <router-link to="/settings" class="nav">Cài đặt</router-link>
        <div class="group">Nghiên cứu</div>
        <router-link to="/market" class="nav">Market Explorer</router-link>
        <router-link to="/competitors" class="nav">Competitor Lab</router-link>
        <router-link to="/keywords" class="nav">Keyword Lab</router-link>
        <router-link to="/launch" class="nav">Channel Launch Studio</router-link>
        <router-link to="/planner" class="nav">Content Planner</router-link>
        <router-link to="/production" class="nav">Production Studio</router-link>
        <router-link to="/music" class="nav">Playlist nhạc</router-link>
        <div class="group">Học từ người xem</div>
        <router-link to="/audience" class="nav">Audience Insights</router-link>
        <router-link to="/learning" class="nav">Analytics & Learning</router-link>
        <div class="group">Kênh</div>
        <router-link v-for="w in store.workspaces.filter((x) => x.status !== 'archived')" :key="w.id"
          :to="w.status === 'draft' ? `/new-channel?ws=${w.id}` : `/workspaces/${w.id}`" class="nav ws" :class="{ draft: w.status === 'draft' }">
          <span class="dot" :class="{ on: !!w.authorization }"></span>{{ w.name }}
        </router-link>
        <router-link to="/new-channel" class="nav add">+ Kênh mới</router-link>
        <div v-if="soon.length" class="group">Sắp có</div>
        <router-link v-for="[slug, name, m] in soon" :key="slug" :to="`/soon/${slug}`" class="nav dim">
          {{ name }} <span class="ms">{{ m }}</span></router-link>
      </nav>
      <div v-if="store.paused" class="paused">⏸ Đang tạm dừng toàn hệ thống</div>
      <div class="ver">Phiên bản {{ version }}</div>
    </aside>
    <main class="main">
      <UpdateBanner />
      <div v-if="store.error" class="error">{{ store.error }}</div>
      <router-view @changed="store.refresh()" />
    </main>
  </div>
</template>

<style scoped>
.shell { display: grid; grid-template-columns: 232px 1fr; min-height: 100vh; }
.side { background: var(--side); color: var(--side-text); padding: 18px 12px; display: flex; flex-direction: column; gap: 6px; position: sticky; top: 0; height: 100vh; overflow-y: auto; }
.brand { color: #fff; font-weight: 700; font-size: 16px; padding: 4px 10px 16px; display: flex; gap: 8px; align-items: center; }
.logo { background: var(--accent); color: #fff; border-radius: 6px; width: 24px; height: 18px; display: grid; place-items: center; font-size: 10px; }
nav { display: flex; flex-direction: column; gap: 2px; }
.nav { text-decoration: none; padding: 7px 10px; border-radius: 7px; display: flex; align-items: center; gap: 8px; }
.nav:hover { background: #ffffff12; }
.nav.router-link-exact-active { background: #ffffff1c; color: var(--side-active); font-weight: 600; }
.nav.dim { opacity: .55; font-size: 13px; }
.ms { margin-left: auto; font-size: 10.5px; border: 1px solid #ffffff30; border-radius: 4px; padding: 0 4px; }
.group { font-size: 11px; text-transform: uppercase; letter-spacing: .06em; color: #7d7b75; padding: 14px 10px 4px; }
.badge { margin-left: auto; background: var(--accent); color: #fff; border-radius: 99px; font-size: 11px; padding: 0 7px; font-weight: 700; }
.dot { width: 7px; height: 7px; border-radius: 50%; background: #55534e; flex: none; }
.dot.on { background: #5cc98d; }
.paused { margin-top: auto; background: #f0b44c22; color: #f0b44c; padding: 8px 10px; border-radius: 7px; font-size: 12.5px; }
.nav.draft { font-style: italic; opacity: .7; }
.nav.add { color: #9a978f; font-size: 13px; }
.ver { margin-top: auto; font-size: 11px; color: #7d7b75; padding: 8px 10px 0; }
.paused + .ver { margin-top: 6px; }
.main { padding: 28px 32px; max-width: 1280px; width: 100%; }
</style>
