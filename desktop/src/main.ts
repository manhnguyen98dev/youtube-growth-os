import { createApp } from "vue";
import { createRouter, createWebHashHistory } from "vue-router";
import App from "./App.vue";
import Portfolio from "./views/Portfolio.vue";
import WorkspaceView from "./views/Workspace.vue";
import Approvals from "./views/Approvals.vue";
import Automation from "./views/Automation.vue";
import Placeholder from "./views/Placeholder.vue";
import Market from "./views/Market.vue";
import Competitors from "./views/Competitors.vue";
import Keywords from "./views/Keywords.vue";
import Launch from "./views/Launch.vue";
import Planner from "./views/Planner.vue";
import Production from "./views/Production.vue";
import Settings from "./views/Settings.vue";
import Audience from "./views/Audience.vue";
import Learning from "./views/Learning.vue";
import Background from "./views/Background.vue";
import Music from "./views/Music.vue";
import NewChannel from "./views/NewChannel.vue";
import Accounts from "./views/Accounts.vue";
import "./style.css";
import { initApi } from "./api";

const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: "/", component: Portfolio },
    { path: "/workspaces/:id", component: WorkspaceView, props: (r) => ({ id: Number(r.params.id) }) },
    { path: "/approvals", component: Approvals },
    { path: "/automation", component: Automation },
    { path: "/market", component: Market },
    { path: "/competitors", component: Competitors },
    { path: "/keywords", component: Keywords },
    { path: "/launch", component: Launch },
    { path: "/planner", component: Planner },
    { path: "/production", component: Production },
    { path: "/settings", component: Settings },
    { path: "/audience", component: Audience },
    { path: "/learning", component: Learning },
    { path: "/background", component: Background },
    { path: "/music", component: Music },
    { path: "/new-channel", component: NewChannel },
    { path: "/accounts", component: Accounts },
    { path: "/soon/:name", component: Placeholder, props: true },
  ],
});

initApi().finally(() => createApp(App).use(router).mount("#app"));
