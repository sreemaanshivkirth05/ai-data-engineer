import { Activity, BarChart3, Database, FolderOpen, Layers3, ShieldCheck, X, LayoutDashboard } from "lucide-react";
import { useStudioSidebar } from "./sidebar";
import { workspaceHref } from "./app-1-data";

const links = [
  { title: "Overview", url: "/studio/", icon: LayoutDashboard, active: true },
  { title: "Data Cleaner", url: "/clean", icon: ShieldCheck, active: false },
  { title: "Data Analysis", url: "/analyst", icon: BarChart3, active: false },
  { title: "Architecture", url: "/architect", icon: Layers3, active: false },
  { title: "Analysis report", url: "/analysis-report", icon: Activity, active: false },
  { title: "Architecture report", url: "/architecture-report", icon: FolderOpen, active: false }
];

export function App1Sidebar() {
  const { open, setOpen } = useStudioSidebar();
  return <>
    {open && <button type="button" aria-label="Close navigation overlay" className="fixed inset-0 z-40 bg-black/70 lg:hidden" onClick={() => setOpen(false)} />}
    <aside aria-label="Workspace navigation" className={
      "fixed inset-y-0 left-0 z-50 flex w-[244px] shrink-0 flex-col border-r border-[#2c3543] bg-[#11161f] transition-transform lg:sticky lg:top-0 lg:h-screen lg:translate-x-0 " +
      (open ? "translate-x-0" : "-translate-x-full")
    }>
      <div className="flex h-16 items-center justify-between border-b border-[#293240] px-5">
        <a href={workspaceHref("/studio/")} className="flex items-center gap-3" aria-label="Data Engineer Studio home">
          <span className="flex size-9 items-center justify-center rounded-lg bg-[#2c6ace] text-white"><Database size={19}/></span>
          <span className="leading-tight"><strong className="block text-sm font-semibold tracking-tight">Data Engineer</strong><span className="text-[11px] text-[#8f9bae]">Studio / 2.0</span></span>
        </a>
        <button type="button" onClick={() => setOpen(false)} aria-label="Close navigation" className="rounded p-1 text-[#b5c0cc] lg:hidden"><X size={20}/></button>
      </div>
      <nav className="flex-1 space-y-1 px-3 py-5">
        <p className="mb-2 px-3 text-[10px] font-semibold uppercase tracking-[.14em] text-[#7d8b9f]">Workspace</p>
        {links.slice(0, 4).map((item) => <a key={item.title} href={workspaceHref(item.url)}
          aria-current={item.active ? "page" : undefined}
          className={"flex items-center gap-3 rounded-md px-3 py-2.5 text-[13px] transition-colors " +
            (item.active ? "bg-[#273853] font-semibold text-[#e6f0ff]" : "text-[#aeb9c9] hover:bg-[#222c3b] hover:text-white")}>
          <item.icon aria-hidden="true" size={17}/>{item.title}
        </a>)}
        <p className="mb-2 mt-7 px-3 text-[10px] font-semibold uppercase tracking-[.14em] text-[#7d8b9f]">Reports</p>
        {links.slice(4).map((item) => <a key={item.title} href={workspaceHref(item.url)}
          className="flex items-center gap-3 rounded-md px-3 py-2.5 text-[13px] text-[#aeb9c9] hover:bg-[#222c3b] hover:text-white">
          <item.icon aria-hidden="true" size={17}/>{item.title}
        </a>)}
      </nav>
      <div className="border-t border-[#293240] p-4">
        <div className="rounded-lg border border-[#344151] bg-[#1d2736] p-3">
          <p className="flex items-center gap-2 text-xs font-semibold text-[#d5e4f5]"><Activity size={14}/> Local workspace</p>
          <p className="mt-1 text-[11px] leading-5 text-[#96a5b9]">Statistics reflect the active session only. No generated team or project metrics.</p>
        </div>
      </div>
    </aside>
  </>;
}
