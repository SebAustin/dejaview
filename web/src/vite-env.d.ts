/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Base URL of the DejaView ingest+read Lambda API (Function URL). No trailing slash. */
  readonly VITE_API_BASE_URL: string;
  /** Shared demo API key sent as the `x-api-key` header on every request. */
  readonly VITE_API_KEY: string;
  /** Set to "1" to run entirely against the in-memory mock fixture dataset (no network calls). */
  readonly VITE_MOCK?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
