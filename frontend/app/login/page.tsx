"use client";
import { useState } from "react";
import { api } from "@/lib/api";

export default function Login() {
  const [u, setU] = useState("demo"); const [p, setP] = useState(""); const [err, setErr] = useState(""); const [busy, setBusy] = useState(false);
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr("");
    try { await api("/auth/me"); await api("/auth/login", { method: "POST", body: { username: u, password: p } }); location.href = "/"; }
    catch (x) { setErr((x as Error).message); setBusy(false); }
  }
  return (
    <form onSubmit={submit} className="card" style={{ maxWidth: 360, margin: "80px auto" }} aria-labelledby="t">
      <h1 id="t">Sign in</h1>
      {err && <div className="alert err" role="alert">{err}</div>}
      <div style={{ display: "grid", gap: 10 }}>
        <label>Username<input value={u} onChange={(e) => setU(e.target.value)} autoComplete="username" required /></label>
        <label>Password<input type="password" value={p} onChange={(e) => setP(e.target.value)} autoComplete="current-password" required /></label>
        <button disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
        <p className="muted">Demo accounts use synthetic data only (see README).</p>
      </div>
    </form>
  );
}
