declare global {
  interface Window { APP_CONFIG?: { apiUrl?: string; isRelayed?: boolean } }
}

/** The address of the backend for `apiUrl` in config.js; empty means that the backend serves this page itself. */
export function apiBase(apiUrl: string | undefined): string {
  return `${(apiUrl ?? '').trim().replace(/\/+$/, '')}/api`;
}

export const API_BASE = apiBase(window.APP_CONFIG?.apiUrl);
