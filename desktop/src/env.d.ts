/// <reference types="vite/client" />
declare module "*.vue" {
  import type { DefineComponent } from "vue";
  const component: DefineComponent<object, object, unknown>;
  export default component;
}
interface ImportMetaEnv {
  readonly VITE_API_BASE?: string;
  readonly VITE_LOCAL_API_TOKEN?: string;
  readonly VITE_OPERATOR_NAME?: string;
}
declare const __APP_VERSION__: string;
