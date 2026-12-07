/// <reference types="vite/client" />
interface ImportMetaEnv {
  readonly VITE_API_MODE?: 'mock' | 'real';
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_POLL_MS?: string;
  /** 'true'면 실제 A03에 topologyHints(배관 잇기)를 보낸다. 서버에 올라갔다는 연락 전에는 켜지 않는다 */
  readonly VITE_TOPOLOGY_HINTS?: string;
}
interface ImportMeta {
  readonly env: ImportMetaEnv;
}
