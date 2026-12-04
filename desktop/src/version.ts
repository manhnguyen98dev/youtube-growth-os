// The installed app's version (from the Tauri bundle when running as the desktop app, else the build's package version).
import { ref } from "vue";
import { IS_DESKTOP } from "./api";

const v = ref<string>(__APP_VERSION__);
let started = false;
export function appVersion() {
  if (!started) {
    started = true;
    if (IS_DESKTOP) import("@tauri-apps/api/app").then((m) => m.getVersion()).then((x) => (v.value = x)).catch(() => {});
  }
  return v;
}
