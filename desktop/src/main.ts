import { createApp } from "vue";
import { createRouter, createWebHashHistory } from "vue-router";
import App from "./App.vue";
import Portfolio from "./views/Portfolio.vue";
import WorkspaceView from "./views/Workspace.vue";
import Approvals from "./views/Approvals.vue";
import Automation from "./views/Automation.vue";
import Placeholder from "./views/Placeholder.vue";
import "./style.css";

const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: "/", component: Portfolio },
    { path: "/workspaces/:id", component: WorkspaceView, props: (r) => ({ id: Number(r.params.id) }) },
    { path: "/approvals", component: Approvals },
    { path: "/automation", component: Automation },
    { path: "/soon/:name", component: Placeholder, props: true },
  ],
});

createApp(App).use(router).mount("#app");
