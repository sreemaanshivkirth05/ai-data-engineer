import { useState } from "react";
import { Activity, BarChart3, FolderOpen, Layers3, ShieldCheck, X, LayoutDashboard, FileText } from "lucide-react";
import { useStudioSidebar } from "./sidebar";
import { type StudioOverview, workspaceHref } from "./app-1-data";

const links = [
  { title: "Overview", url: "/studio/", icon: LayoutDashboard, active: true },
  { title: "Data Cleaner", url: "/clean", icon: ShieldCheck, active: false },
  { title: "Data Analysis", url: "/analyst", icon: BarChart3, active: false },
  { title: "Architecture", url: "/architect", icon: Layers3, active: false },
  { title: "Analysis report", url: "/analysis-report", icon: FileText, active: false },
  { title: "Architecture report", url: "/architecture-report", icon: FolderOpen, active: false }
];

type Props = { overview: StudioOverview; onRefresh: () => void | Promise<void> };

export function App1Sidebar({ overview, onRefresh }: Props) {
  const { open, setOpen } = useStudioSidebar();
  const [clearing, setClearing] = useState(false);
  const [error, setError] = useState("");
  const dataset = overview.dataset;

  async function clearDataset() {
    setClearing(true);
    setError("");
    try {
      const response = await fetch("/api/studio/clear-dataset", {
        method: "POST", credentials: "same-origin"
      });
      if (!response.ok) throw new Error("Unable to clear the active dataset");
      await onRefresh();
    } catch {
      setError("Unable to clear the dataset. Try again.");
    } finally {
      setClearing(false);
    }
  }

  return <>
    {open && <button type="button" aria-label="Close navigation overlay" className="fixed inset-0 z-40 bg-black/70 lg:hidden" onClick={() => setOpen(false)} />}
    <aside aria-label="Workspace navigation" className={
      "fixed inset-y-0 left-0 z-50 flex w-[244px] shrink-0 flex-col border-r border-[#303846] bg-[#11161f] transition-transform lg:sticky lg:top-0 lg:h-screen lg:translate-x-0 " +
      (open ? "translate-x-0" : "-translate-x-full")
    }>
      <div className="flex h-16 shrink-0 items-center justify-between border-b border-[#303846] px-5">
        <a href={workspaceHref("/studio/")} className="flex items-center gap-3" aria-label="AI Data Engineer dashboard">
          <span className="flex size-9 items-center justify-center rounded-lg bg-[#2c6ace] text-white"><ShieldCheck size={19}/></span>
          <span className="leading-tight"><strong className="block text-sm font-semibold tracking-tight">Data Engineer</strong><span className="text-[11px] text-[#9faabb]">Studio / 2.0</span></span>
        </a>
        <button type="button" onClick={() => setOpen(false)} aria-label="Close navigation" className="rounded p-1 text-[#b5c0cc] lg:hidden"><X size={20}/></button>
      </div>
      <nav className="min-h-[180px] flex-1 space-y-1 overflow-y-auto px-3 py-5" aria-label="Workspaces and reports">
        <p className="mb-2 px-3 text-[10px] font-semibold uppercase tracking-[.13em] text-[#9faabb]">Workspace</p>
        {links.slice(0, 4).map(item => <a key={item.title} href={workspaceHref(item.url)}
          aria-current={item.active ? "page" : undefined}
          className={"my-[2px] flex h-[39px] items-center gap-3 rounded-md px-3 text-[13px] transition-colors " +
            (item.active ? "bg-[#243e61] font-semibold text-[#e6ebf3]" : "text-[#9faabb] hover:bg-[#222c3b] hover:text-white")}>
          <item.icon aria-hidden="true" size={18}/>{item.title}
        </a>)}
        <p className="mb-2 mt-7 px-3 text-[10px] font-semibold uppercase tracking-[.13em] text-[#9faabb]">Reports</p>
        {links.slice(4).map(item => <a key={item.title} href={workspaceHref(item.url)}
          className="my-[2px] flex h-[39px] items-center gap-3 rounded-md px-3 text-[13px] text-[#9faabb] hover:bg-[#222c3b] hover:text-white">
          <item.icon aria-hidden="true" size={18}/>{item.title}
        </a>)}
      </nav>
      <section className="mx-[14px] mb-[10px] shrink-0 rounded-lg border border-[#303846] bg-[#202938] p-3" aria-label="Active dataset">
        <p className="text-[10px] font-semibold uppercase tracking-[.08em] text-[#9faabb]">Active dataset</p>
        <p className="mt-1 break-words text-xs font-semibold text-[#e6ebf3]">{dataset?.name || "No shared dataset"}</p>
        <p className="mt-1 text-[11px] leading-5 text-[#9faabb]">{dataset
          ? [dataset.format, dataset.size_kb == null ? null : dataset.size_kb + " KB"].filter(Boolean).join(" · ")
          : "Upload a file in Data Cleaner to begin."}</p>
        <div className="mt-3 flex flex-wrap gap-1.5">
          <a href={workspaceHref("/analyst")} className="rounded border border-[#303846] bg-[#1a202b] px-2 py-1 text-[11px] text-[#e6ebf3] hover:bg-[#29384b]">Analyze</a>
          <a href={workspaceHref("/architect")} className="rounded border border-[#303846] bg-[#1a202b] px-2 py-1 text-[11px] text-[#e6ebf3] hover:bg-[#29384b]">Architect</a>
          <button type="button" disabled={!dataset || clearing} onClick={() => void clearDataset()} className="rounded border border-[#303846] bg-[#1a202b] px-2 py-1 text-[11px] text-[#f1aaa7] hover:bg-[#29384b] disabled:opacity-50">Clear</button>
        </div>
        {error && <p role="alert" className="mt-2 text-[11px] text-[#f1aaa7]">{error}</p>}
      </section>
      <div className="shrink-0 border-t border-[#303846] px-5 py-4">
        <p className="flex items-center gap-2 text-xs font-semibold text-[#e6ebf3]"><Activity size={14}/> Local workspace</p>
        <p className="mt-1 text-[11px] leading-5 text-[#9faabb]">Your active dataset is scoped to this browser session.</p>
      </div>
    </aside>
  </>;
}
