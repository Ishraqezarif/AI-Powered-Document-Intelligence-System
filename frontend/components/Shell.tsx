"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, J } from "@/lib/api";

const LINKS = [["/", "Upload"], ["/review", "Review queue"], ["/search", "Search"], ["/compare", "Compare"]];

export default function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname(); const router = useRouter();
  const [me, setMe] = useState<J>(undefined);
  useEffect(() => {
    api("/auth/me").then((m) => {
      setMe(m);
      if (!m.authenticated && path !== "/login") router.replace("/login");
    }).catch(() => setMe({ authenticated: false }));
  }, [path, router]);
  if (path === "/login") return <main>{children}</main>;
  if (me === undefined) return <main><p className="muted" role="status">Loading…</p></main>;
  if (!me.authenticated) return <main><p className="muted">Redirecting to sign in…</p></main>;
  return (
    <>
      <header className="nav">
        <strong>DocIntel</strong>
        <nav aria-label="Main" style={{ display: "contents" }}>
          {LINKS.map(([h, t]) => <Link key={h} href={h} aria-current={(h === "/" ? path === "/" : path.startsWith(h)) ? "page" : undefined}>{t}</Link>)}
        </nav>
        <span className="sp" />
        <span className="muted">{me.username}</span>
        <button className="secondary" onClick={async () => { await api("/auth/logout", { method: "POST" }); location.href = "/login"; }}>Sign out</button>
      </header>
      <main>{children}</main>
    </>
  );
}
