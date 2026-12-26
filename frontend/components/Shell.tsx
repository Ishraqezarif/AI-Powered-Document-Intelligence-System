"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, J } from "@/lib/api";
import Logo from "./Logo";

const LINKS = [["/", "Upload"], ["/review", "Review queue"], ["/search", "Search"], ["/compare", "Compare"]];
const AUTH_PATHS = ["/login", "/signup"];

export default function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname(); const router = useRouter();
  const [me, setMe] = useState<J>(undefined);
  const onAuthPage = AUTH_PATHS.includes(path);
  const nav = useRef<HTMLElement>(null);
  const [pill, setPill] = useState<{ left: number; width: number } | null>(null);
  const [glide, setGlide] = useState(false);
  const authed = !!me?.authenticated;
  // one pill that glides to the active link (measured, so it follows font loading and resizes)
  useLayoutEffect(() => {
    if (!authed) return;
    const place = () => {
      const a = nav.current?.querySelector<HTMLElement>('a[aria-current="page"]');
      setPill(a ? { left: a.offsetLeft, width: a.offsetWidth } : null);
    };
    place();
    const t = requestAnimationFrame(() => setGlide(true)); // no animation on the very first placement
    window.addEventListener("resize", place);
    document.fonts?.ready.then(place);
    return () => { cancelAnimationFrame(t); window.removeEventListener("resize", place); };
  }, [path, authed]);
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
        <Link href="/" className="brand" aria-label="Document Intelligence System, home"><Logo size={28} /> <span className="brand-name">Document Intelligence System</span></Link>
        <nav aria-label="Main" className="mainnav" ref={nav}>
          <span className={`pill ${glide ? "glide" : ""}`} aria-hidden="true" style={pill ? { transform: `translateX(${pill.left}px)`, width: pill.width, opacity: 1 } : { opacity: 0 }} />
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
