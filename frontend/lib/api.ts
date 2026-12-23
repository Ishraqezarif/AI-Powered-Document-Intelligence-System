/* eslint-disable @typescript-eslint/no-explicit-any */
export type J = any;
const BASE = "/api/v1";

function csrf(): string {
  const m = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/);
  return m ? decodeURIComponent(m[1]) : "";
}

export class ApiError extends Error {
  status: number; details: J;
  constructor(status: number, message: string, details?: J) { super(message); this.status = status; this.details = details; }
}

export async function api(path: string, opts: { method?: string; body?: J; form?: FormData } = {}): Promise<J> {
  const method = opts.method || "GET";
  const headers: Record<string, string> = {};
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(opts.body); }
  if (method !== "GET") headers["X-CSRFToken"] = csrf();
  const res = await fetch(BASE + path, { method, headers, body, credentials: "same-origin" });
  if (res.status === 204) return null;
  let data: J = null;
  try { data = await res.json(); } catch { /* non-json */ }
  if (!res.ok) {
    const e = data?.error;
    throw new ApiError(res.status, e?.message && e.message !== "Request failed." ? e.message : fieldMessage(e?.details) || `Request failed (${res.status})`, e?.details);
  }
  return data;
}

function fieldMessage(d: J): string {
  if (!d || typeof d !== "object") return "";
  return Object.entries(d).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(" ") : String(v)}`).join("; ");
}

export const qs = (o: Record<string, string | undefined>) => {
  const p = new URLSearchParams();
  Object.entries(o).forEach(([k, v]) => { if (v) p.set(k, v); });
  const s = p.toString();
  return s ? `?${s}` : "";
};

export const isActive = (s: string) => s === "queued" || s === "processing";
