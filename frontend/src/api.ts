/**
 * Typed client for the StepBound Phase 1 API (docs/PHASE1_PLAN.md).
 * All requests go to same-origin `/api/...` (Vite proxies to the FastAPI backend),
 * with credentials included so the HttpOnly session cookie is sent.
 *
 * Response shapes the plan leaves open are marked ASSUMPTION; see frontend/README.md.
 */

export type ProviderName = "fitbit" | "mock";

/** ISO calendar date, e.g. "2026-12-19". */
export type ISODate = string;
/** ISO 8601 timestamp. */
export type ISODateTime = string;

/** ASSUMPTION: GET /api/auth/me and POST /api/auth/dev-login return this. */
export interface User {
  id: number;
  email: string;
  created_at?: ISODateTime;
}

/**
 * GET /api/oauth/connections returns {connections: [...]}, one entry per available provider
 * (connected or not; see ConnectionOut in backend/app/api/oauth.py).
 */
export interface OAuthConnection {
  provider: ProviderName | string;
  display_name: string;
  connected: boolean;
  scopes: string[];
  last_synced_at: ISODateTime | null;
  connected_at: ISODateTime | null;
}

/** ASSUMPTION: GET /api/oauth/data-contract. */
export interface ContractItem {
  data: string;
  status: string; // "ON" | "NEVER_REQUESTED"
  detail: string;
}

export interface ProviderScopes {
  provider: string;
  requested_scopes: string[];
  granted_scopes: string[] | null;
  scope_also_permits: string[];
  note: string;
}

export interface DataContract {
  collected: ContractItem[];
  never_requested: ContractItem[];
  providers: ProviderScopes[];
  retention: string;
}

/** SyncResult from app/services/ledger.py (fields fixed by the plan). */
export interface SyncResult {
  delta_steps: number;
  coins_awarded: number;
  buckets_changed: number;
  coins_balance: number;
}

/** ASSUMPTION: GET /api/steps/ledger?days=14 returns an array of these, newest first. */
export interface LedgerEntry {
  provider: ProviderName | string;
  bucket_start: ISODate;
  bucket_end: ISODate;
  raw_steps_total: number;
  delta_steps_applied: number;
  coins_awarded: number;
  synced_at: ISODateTime;
}

/** GET /api/me/wallet (fields fixed by the plan). */
export interface Wallet {
  coins: number;
  scrap: number;
  boss_shards: number;
}

export interface MockSyncRequest {
  day?: ISODate;
  total_steps: number;
}

export class ApiError extends Error {
  readonly status: number;
  readonly body: unknown;

  constructor(status: number, message: string, body: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

/** Pull a readable message out of a FastAPI error body ({detail: string | [{msg}]}). */
function errorMessage(status: number, body: unknown): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      const msgs = detail
        .map((d) => (d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : ""))
        .filter(Boolean);
      if (msgs.length) return msgs.join("; ");
    }
  }
  if (status === 401) return "Not signed in.";
  return `Request failed (${status}).`;
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";

  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      credentials: "include",
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, "Can't reach the StepBound server. Is the backend running?", null);
  }

  if (res.status === 204) return undefined as T;

  const text = await res.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = text;
    }
  }

  if (!res.ok) throw new ApiError(res.status, errorMessage(res.status, parsed), parsed);
  return parsed as T;
}

/** Today's date in the user's local timezone as YYYY-MM-DD. */
export function localToday(): ISODate {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export const api = {
  // --- auth ---
  devLogin: (email: string) => request<User>("POST", "/api/auth/dev-login", { email }),
  me: () => request<User>("GET", "/api/auth/me"),
  logout: () => request<void>("POST", "/api/auth/logout"),

  // --- oauth ---
  connections: async () =>
    (await request<{ connections: OAuthConnection[] }>("GET", "/api/oauth/connections")).connections,
  dataContract: () => request<DataContract>("GET", "/api/oauth/data-contract"),
  /**
   * ASSUMPTION: /start answers with a 302 redirect (to the provider's consent page, or
   * straight back to /connect?status=ok for mock), so it is opened as a full-page
   * navigation rather than fetched. This returns the URL to navigate to.
   */
  oauthStartUrl: (provider: ProviderName) => `/api/oauth/${encodeURIComponent(provider)}/start?redirect=true`,
  startOAuth: (provider: ProviderName) => {
    window.location.assign(api.oauthStartUrl(provider));
  },
  disconnect: (provider: ProviderName | string) =>
    request<void>("DELETE", `/api/oauth/${encodeURIComponent(provider)}`),

  // --- steps & wallet ---
  // Backend wraps results as {result, wallet} and {entries}; unwrap to keep pages simple.
  sync: async () =>
    (await request<{ result: SyncResult; wallet: Wallet }>("POST", "/api/steps/sync")).result,
  mockSync: async (payload: MockSyncRequest) =>
    (await request<{ result: SyncResult; wallet: Wallet }>("POST", "/api/steps/mock-sync", payload)).result,
  ledger: async (days = 14) =>
    (await request<{ entries: LedgerEntry[] }>("GET", `/api/steps/ledger?days=${days}`)).entries,
  wallet: () => request<Wallet>("GET", "/api/me/wallet"),
};
