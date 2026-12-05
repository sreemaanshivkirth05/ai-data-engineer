import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowRight, BarChart3, Layers3, ServerCog, ShieldCheck } from "lucide-react";
import { useOverview } from "@/hooks/queries";
import { Alert, Badge, EmptyState, PageHeader, Panel, PanelBody, PanelHeader, Skeleton, Stat } from "@/components/ui/primitives";
import { TrustLedger } from "@/components/cleaner/TrustLedger";
import { UploadCard } from "@/components/UploadCard";
import { displayName, fmtInt, fmtPct, fmtWhen, humanize } from "@/lib/format";

const workflows = [
  { to: "/cleaner", icon: ShieldCheck, title: "Clean and validate", body: "Check integrity, see exactly what changed, and approve safe corrections." },
  { to: "/analyst", icon: BarChart3, title: "Ask a question", body: "Get a direct answer with charts, KPIs and the evidence behind them." },
  { to: "/architect", icon: Layers3, title: "Design the pipeline", body: "Produce a data contract, storage layout, security model and cost estimate." },
  { to: "/jobs", icon: ServerCog, title: "Scan a large file", body: "Queue read-only validation for files too large to clean in one request." }
];

export default function Overview() {
  const { data, isLoading, error } = useOverview();
  const ds = data?.dataset;
  const missing = (data?.missing_by_column ?? []).filter(c => c.missing > 0).slice(0, 8);

  return (
    <>
      <PageHeader title="Overview" description="The health of your active dataset and the state of each workspace in this session." />
      {error && <Alert tone="bad" title="The Studio server did not respond" className="mb-5">Start the backend with <code className="num">uvicorn app:app --reload</code> and refresh.</Alert>}
      {data?.message && <Alert tone="warn" className="mb-5">{data.message}</Alert>}

      {isLoading ? (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{[0, 1, 2, 3].map(i => <Skeleton key={i} className="h-24" />)}</div>
      ) : !ds ? (
        <Panel>
          <PanelHeader title="Load a dataset to begin" description="Cleaning, analysis and architecture all work from one shared dataset, so you only upload once." />
          <PanelBody><UploadCard /></PanelBody>
        </Panel>
      ) : (
        <div className="space-y-6">
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <Stat label="Rows" value={fmtInt(ds.rows)} hint={displayName(ds.name)} />
            <Stat label="Columns" value={fmtInt(ds.columns)} hint={ds.format ?? undefined} />
            <Stat label="Missing cells" value={fmtPct(ds.missing_pct, 2)} hint="Share of all cells"
              tone={(ds.missing_pct ?? 0) > 10 ? "warn" : undefined} />
            <Stat label="Exact duplicate rows" value={fmtInt(ds.duplicate_rows)}
              tone={(ds.duplicate_rows ?? 0) > 0 ? "warn" : undefined} hint="Candidates only; nothing is deleted" />
          </div>

          {data?.latest_cleaning_run && (
            <div>
              <div className="mb-2 flex items-center justify-between">
                <h2 className="text-sm">Latest cleaning run</h2>
                <Link to="/cleaner" className="inline-flex items-center gap-1 text-xs text-brand">Open cleaner <ArrowRight className="size-3" /></Link>
              </div>
              <TrustLedger run={data.latest_cleaning_run} compact />
            </div>
          )}

          <div className="grid gap-6 xl:grid-cols-5">
            <Panel className="xl:col-span-3">
              <PanelHeader title="Where values are missing" description="Columns with the most empty cells, as a count of rows." />
              <PanelBody>
                {missing.length === 0 ? (
                  <p className="py-10 text-center text-xs text-muted">No missing values were found in this dataset.</p>
                ) : (
                  <div className="h-[280px]" role="img" aria-label={`Bar chart of missing values. Highest: ${missing[0].name} with ${missing[0].missing} rows.`}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={missing} layout="vertical" margin={{ left: 8, right: 16 }}>
                        <CartesianGrid horizontal={false} stroke="hsl(var(--line))" />
                        <XAxis type="number" stroke="hsl(var(--muted))" fontSize={11} tickLine={false} />
                        <YAxis type="category" dataKey="name" width={120} stroke="hsl(var(--muted))" fontSize={11} tickLine={false} />
                        <Tooltip cursor={{ fill: "hsl(var(--raised))" }}
                          contentStyle={{ background: "hsl(var(--surface))", border: "1px solid hsl(var(--line))", borderRadius: 6, fontSize: 12 }} />
                        <Bar dataKey="missing" radius={[0, 3, 3, 0]}>
                          {missing.map((_, i) => <Cell key={i} fill="hsl(var(--brand))" />)}
                        </Bar>
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </PanelBody>
            </Panel>
            <Panel className="xl:col-span-2">
              <PanelHeader title="Session" />
              <PanelBody className="space-y-3 text-xs">
                <Row k="Dataset" v={displayName(ds.name)} />
                <Row k="Updated" v={fmtWhen(data?.updated_at)} />
                {data?.latest_cleaner_job && (
                <Row k="Latest queued scan" v={
                  <Link to="/jobs" className="inline-flex items-center gap-1.5 text-brand">
                    <ServerCog className="size-3" />{humanize(data.latest_cleaner_job.state)}
                  </Link>} />
              )}
              <Row k="Analysis report" v={<Badge tone={data?.latest_analysis_available ? "ok" : "neutral"}>{data?.latest_analysis_available ? "Available" : "Not run"}</Badge>} />
                <Row k="Architecture report" v={<Badge tone={data?.latest_architecture_available ? "ok" : "neutral"}>{data?.latest_architecture_available ? "Available" : "Not run"}</Badge>} />
              </PanelBody>
            </Panel>
          </div>
        </div>
      )}

      <h2 className="mb-3 mt-10 text-sm">Workspaces</h2>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {workflows.map(w => (
          <Link key={w.to} to={w.to} className="group rounded-lg border border-line bg-surface p-5 transition-colors hover:border-brand/60">
            <w.icon className="size-5 text-brand" aria-hidden="true" />
            <p className="mt-3 text-sm font-medium">{w.title}</p>
            <p className="mt-1 text-xs leading-5 text-muted">{w.body}</p>
            <span className="mt-4 inline-flex items-center gap-1 text-xs text-brand">Open <ArrowRight className="size-3 transition-transform group-hover:translate-x-0.5" /></span>
          </Link>
        ))}
      </div>
      {!isLoading && !ds && !error && <div className="mt-6"><EmptyState title="Nothing to show yet">Statistics appear here once a dataset is loaded. No example numbers are invented.</EmptyState></div>}
    </>
  );
}

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return <div className="flex items-center justify-between gap-4 border-b border-line/60 pb-3 last:border-0 last:pb-0"><span className="text-muted">{k}</span><span className="min-w-0 truncate text-right">{v}</span></div>;
}
