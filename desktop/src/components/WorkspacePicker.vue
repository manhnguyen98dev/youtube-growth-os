<script setup lang="ts">
import { watchEffect } from "vue";
import { store } from "../store";
import { researchState } from "../research";

watchEffect(() => {
  if (!researchState.workspaceId && store.workspaces.length) researchState.workspaceId = store.workspaces[0].id;
});
</script>

<template>
  <div class="picker">
    <span class="muted">Kênh</span>
    <button v-for="w in store.workspaces" :key="w.id" :class="{ on: researchState.workspaceId === w.id }"
            @click="researchState.workspaceId = w.id">
      {{ w.name }} <span class="mk">{{ w.market_country }} · {{ w.language }}</span>
    </button>
  </div>
</template>

<style scoped>
.picker { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; margin-bottom: 18px; }
.picker > span { font-size: 12px; margin-right: 4px; }
button { padding: 5px 12px; border-radius: 99px; font-size: 13px; }
button.on { background: var(--text); color: var(--bg); border-color: var(--text); }
.mk { opacity: .6; font-size: 11.5px; margin-left: 4px; }
</style>
