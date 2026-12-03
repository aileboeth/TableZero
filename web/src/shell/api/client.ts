// REST client. Base URL resolution:
//  - single-port (served by server/app.py): same origin, god token injected into window.
//  - dev (vite :5173): same origin via vite proxy; token from /api/v1/bootstrap.
//  - override with ?api=http://127.0.0.1:8766 (stored in localStorage).

declare global {
  interface Window {
    __TABLEZERO_GOD_TOKEN__?: string;
  }
}

const API_KEY = "tz.apiBase";

function resolveBase(): string {
  const q = new URLSearchParams(location.search).get("api");
  if (q) {
    localStorage.setItem(API_KEY, q.replace(/\/$/, ""));
  }
  return localStorage.getItem(API_KEY) ?? "";
}

export const API_BASE = resolveBase();

export function wsUrl(path: string): string {
  if (API_BASE) return API_BASE.replace(/^http/, "ws") + path;
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${location.host}${path}`;
}

export class ApiError extends Error {
  status: number;
  code: string;
  hint: string;
  body: any;
  constructor(status: number, body: any) {
    const msg =
      (body && (body.reason || body.message || (typeof body.detail === "string" ? body.detail : ""))) ||
      `HTTP ${status}`;
    super(msg);
    this.status = status;
    this.code = body?.error_code ?? "ERR_HTTP";
    this.hint = body?.hint ?? "";
    this.body = body;
  }
}

let godTokenPromise: Promise<string> | null = null;
export interface BootstrapInfo {
  god_token: string;
  base_url: string;
  cli_path: string;
  mcp_path: string;
  version: string;
}
let bootstrapInfo: BootstrapInfo | null = null;

export function getBootstrap(): BootstrapInfo | null {
  return bootstrapInfo;
}

export function godToken(): Promise<string> {
  if (godTokenPromise) return godTokenPromise;
  const fetched = raw<BootstrapInfo>("GET", "/api/v1/bootstrap").then((info) => {
    bootstrapInfo = info;
    return info.god_token;
  });
  const injected = window.__TABLEZERO_GOD_TOKEN__;
  if (injected) {
    // Single-port mode: answer at once; bootstrap only fills in metadata (cli path etc).
    fetched.catch(() => undefined);
    godTokenPromise = Promise.resolve(injected);
  } else {
    godTokenPromise = fetched.catch((err) => {
      godTokenPromise = null;
      throw err;
    });
  }
  return godTokenPromise;
}

async function raw<T>(method: string, path: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
  const res = await fetch(API_BASE + path, {
    method,
    headers: { "Content-Type": "application/json", ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { message: text };
  }
  if (!res.ok) throw new ApiError(res.status, data);
  return data as T;
}

export const api = {
  public<T>(method: string, path: string, body?: unknown) {
    return raw<T>(method, path, body);
  },
  async god<T>(method: string, path: string, body?: unknown) {
    const tok = await godToken();
    return raw<T>(method, path, body, { "X-God-Token": tok });
  },
  seat<T>(token: string, method: string, path: string, body?: unknown) {
    return raw<T>(method, path, body, { "X-Seat-Token": token });
  },
  async download(path: string, filename: string) {
    const tok = await godToken();
    const res = await fetch(API_BASE + path, { headers: { "X-God-Token": tok } });
    if (!res.ok) throw new ApiError(res.status, await res.json().catch(() => null));
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  },
};

export function errorText(err: unknown): string {
  if (err instanceof ApiError) return err.hint ? `${err.message}（${err.hint}）` : err.message;
  if (err instanceof Error) return err.message;
  return String(err);
}
