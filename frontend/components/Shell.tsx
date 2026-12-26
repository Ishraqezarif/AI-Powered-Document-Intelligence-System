"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, J } from "@/lib/api";
import Logo from "./Logo";

const LINKS = [["/", "Upload"], ["/review", "Review queue"], ["/search", "Search"], ["/compare", "Compare"]];
const AUTH_PATHS = ["/login", "/signup"];

export default function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname(); const router = useRouter();
  const [me, setMe] = useState<J>(undefined);
  const onAuthPage = AUTH_PATHS.includes(path);
  useEffect(() => {
    api("/auth/me").then((m) => {
      setMe(m);
      if (!m.authenticated && !onAuthPage) router.replace("/login");
    }).catch(() => setMe({ authenticated: false }));
  }, [path, router, onAuthPage]);
  if (onAuthPage) return <>{children}</>;
  if (me === undefined) return <main><p className="muted" role="status">Loading…</p></main>;
  if (!me.authenticated) return <main><p className="muted">Redirecting to sign in…</p></main>;
  return (
    <>
      <header className="nav">
        <Link href="/" className="brand"><Logo size={28} /> DocIntel</Link>
        <nav aria-label="Main" style={{ display: "contents" }}>
          {LINKS.map(([h, t]) => <Link key={h} href={h} className="navlink" aria-current={(h === "/" ? path === "/" : path.startsWith(h)) ? "page" : undefined}>{t}</Link>)}
        </nav>
        <span className="sp" />
        <span className="userchip"><span className="avatar" aria-hidden="true">{(me.username || "?").slice(0, 1).toUpperCase()}</span>{me.username}</span>
        <button className="secondary" onClick={async () => { await api("/auth/logout", { method: "POST" }); location.href = "/login"; }}>Sign out</button>
      </header>
      <main>{children}</main>
    </>
  );
}
