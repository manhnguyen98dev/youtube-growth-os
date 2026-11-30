// Minimal shared state (no Pinia needed yet): workspace list + pending-approval count for the sidebar.
import { reactive } from "vue";
import { api, type Workspace } from "./api";

export const store = reactive({
  workspaces: [] as Workspace[],
  pendingApprovals: 0,
  paused: false,
  error: "" as string,
  async refresh() {
    try {
      const [ws, summary] = await Promise.all([
        api.get<Workspace[]>("/api/workspaces"),
        api.get<{ totals: { awaiting_approval: number }; global_pause: boolean }>("/api/portfolio/summary"),
      ]);
      this.workspaces = ws;
      this.pendingApprovals = summary.totals.awaiting_approval;
      this.paused = summary.global_pause;
      this.error = "";
    } catch (e) {
      this.error = (e as Error).message;
    }
  },
});
