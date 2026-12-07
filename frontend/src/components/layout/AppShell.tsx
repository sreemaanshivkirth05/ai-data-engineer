import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, Link } from "react-router-dom";
import { Command, Menu, Moon, Sun, X, Database, ShieldCheck, UserCheck } from "lucide-react";
import { useOverview } from "@/hooks/queries";
import { useTheme } from "@/hooks/useTheme";
import { Badge, Button } from "@/components/ui/primitives";
import { displayName, fmtBytesKb } from "@/lib/format";
import { cn } from "@/lib/utils";
import { NAV } from "./nav";
import { CommandPalette } from "./CommandPalette";

function ActiveDataset() {
  const { data } = useOverview();
  const ds = data?.dataset;
  return (
    <div className="mx-3 mb-3 rounded-md border border-line bg-bg p-3">
      <p className="mb-1.5 text-2xs text-muted">Active dataset</p>
      {ds ? (
        <>
          <p className="truncate text-xs font-medium" title={displayName(ds.name)}>{displayName(ds.name)}</p>
          <p className="num mt-0.5 text-2xs text-muted">
            {ds.rows !== null ? `${ds.rows.toLocaleString()} rows · ` : ""}{fmtBytesKb(ds.size_kb)}
          </p>
        </>
      ) : (
        <p className="text-xs text-muted">None selected. <Link to="/datasets" className="text-brand underline underline-offset-2">Upload one</Link></p>
      )}
    </div>
  );
}

function AccessNote() {
  const { data } = useOverview();
  const access = data?.studio_access;
  if (!access) return <div className="border-t border-line px-4 py-3 text-2xs text-muted">Checking access…</div>;

  // Signing out is a state-changing action, so it is a real form post rather
  // than a link: a GET that ends a session can be triggered by anything that
  // prefetches a URL.
  return (
    <div className="border-t border-line px-4 py-3 text-2xs leading-4 text-muted">
      {access.mode === "authenticated" ? (
        <>
          <span className="flex items-center gap-1.5 text-fg"><UserCheck className="size-3" />{access.account}</span>
          {access.workspace && (
            <span className="mt-0.5 block truncate" title={access.workspace}>
              {access.workspace}
            </span>
          )}
          <span className="mt-0.5 block">
            {access.role === "owner" ? "Owner — can invite and approve"
              : access.role === "approver" ? "Can approve corrections"
              : "Read and analyze only"}
          </span>
          <div className="mt-2 flex items-center gap-2">
            <a href="/workspace" className="underline decoration-line underline-offset-2 hover:text-fg">
              Workspace
            </a>
            <span aria-hidden>·</span>
            <a href="/account" className="underline decoration-line underline-offset-2 hover:text-fg">
              Account
            </a>
            <span aria-hidden>·</span>
            <form method="post" action="/logout" className="inline">
              <button type="submit" className="underline decoration-line underline-offset-2 hover:text-fg">
                Sign out
              </button>
            </form>
          </div>
        </>
      ) : (
        <>
          Local workspace · no sign-in
          <span className="mt-0.5 block">Anyone with this browser session can approve.</span>
          <a href="/login" className="mt-2 inline-block underline decoration-line underline-offset-2 hover:text-fg">
            Sign in
          </a>
        </>
      )}
    </div>
  );
}

export function AppShell() {
  const [open, setOpen] = useState(false);
  const [palette, setPalette] = useState(false);
  const { theme, toggle } = useTheme();
  const { data, isError } = useOverview();
  const location = useLocation();

  useEffect(() => { setOpen(false); }, [location.pathname]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setPalette(p => !p); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const current = NAV.find(n => (n.end ? location.pathname === n.to : location.pathname.startsWith(n.to)));
  const ds = data?.dataset;

  return (
    <div className="flex min-h-screen">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[60] focus:rounded focus:bg-brand focus:px-3 focus:py-2 focus:text-brand-fg">Skip to content</a>
      {open && <button aria-label="Close navigation" className="fixed inset-0 z-40 bg-black/60 lg:hidden" onClick={() => setOpen(false)} />}
      <aside aria-label="Primary" className={cn(
        "fixed inset-y-0 left-0 z-50 flex w-[240px] flex-col border-r border-line bg-surface transition-transform lg:sticky lg:top-0 lg:h-screen lg:translate-x-0",
        open ? "translate-x-0" : "-translate-x-full")}>
        <div className="flex h-14 items-center justify-between border-b border-line px-4">
          <Link to="/" className="flex items-center gap-2.5" aria-label="AI Data Engineer Studio home">
            <span className="flex size-8 items-center justify-center rounded-md bg-brand text-brand-fg"><ShieldCheck className="size-4" /></span>
            <span className="leading-tight">
              <strong className="block text-sm font-semibold">Data Engineer</strong>
              <span className="text-2xs text-muted">Studio</span>
            </span>
          </Link>
          <button className="rounded p-1 text-muted lg:hidden" onClick={() => setOpen(false)} aria-label="Close navigation"><X className="size-5" /></button>
        </div>
        <nav aria-label="Workspaces" className="flex-1 space-y-0.5 overflow-y-auto p-3">
          {NAV.map(item => (
            <NavLink key={item.to} to={item.to} end={item.end ?? false}
              className={({ isActive }) => cn(
                "flex h-9 items-center gap-3 rounded-md px-3 text-[13px] transition-colors",
                isActive ? "bg-brand/12 font-medium text-brand" : "text-muted hover:bg-raised hover:text-fg")}>
              <item.icon className="size-4" aria-hidden="true" />{item.label}
            </NavLink>
          ))}
        </nav>
        <ActiveDataset />
        <AccessNote />
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-line bg-bg/90 px-4 backdrop-blur sm:px-6">
          <Button variant="ghost" size="icon" className="lg:hidden" aria-label="Open navigation" onClick={() => setOpen(true)}><Menu className="size-5" /></Button>
          <div className="min-w-0">
            <p className="truncate text-sm font-medium">{current?.label ?? "Studio"}</p>
          </div>
          <div className="ml-auto flex items-center gap-2">
            {isError && <Badge tone="bad">Server unreachable</Badge>}
            {ds && <Badge tone="ok" className="hidden max-w-[240px] truncate sm:inline-flex"><Database className="size-3" />{displayName(ds.name)}</Badge>}
            <Button size="sm" className="hidden sm:inline-flex" onClick={() => setPalette(true)} aria-label="Open command palette">
              <Command className="size-3.5" /> Search <kbd className="num ml-1 rounded border border-line px-1 text-2xs text-muted">Ctrl K</kbd>
            </Button>
            <Button variant="ghost" size="icon" onClick={toggle} aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}>
              {theme === "dark" ? <Sun className="size-4" /> : <Moon className="size-4" />}
            </Button>
          </div>
        </header>
        <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[1360px] flex-1 px-4 py-6 outline-none sm:px-6 sm:py-8">
          <Outlet />
        </main>
      </div>
      <CommandPalette open={palette} onOpenChange={setPalette} />
    </div>
  );
}
