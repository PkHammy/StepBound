/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** "true" shows mock-provider tools in a production build (always shown in dev). */
  readonly VITE_ENABLE_MOCK?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
