"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity, ArrowRight, BarChart3, CheckCircle2, Database,
  FileSpreadsheet, GitBranch, Layers3, RefreshCw, Search, ShieldCheck
} from "lucide-react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { SidebarInset, SidebarProvider, SidebarTrigger } from "@/components/ui/app-1-utils/sidebar";
import { App1Sidebar } from "@/components/ui/app-1-utils/app-1-sidebar";
import {
  emptyOverview, fetchStudioOverview, workspaceHref,
  type StudioOverview
} from "@/components/ui/app-1-utils/app-1-data";

function numberOrDash(value: number | null | undefined): string {
  return typeof value === "number" ? new Intl.NumberFormat("en-US").format(value) : "—";
}

const workflows = [
  { title: "Data Cleaner", description: "Profile, validate, and review dataset transformations before analysis.", icon: ShieldCheck, link: "/clean" },
  { title: "Data Analysis", description: "Ask questions, create meaningful charts, and generate evidence-led reports.", icon: BarChart3, link: "/analyst" },
  { title: "Architecture Studio", description: "Design data pipelines, storage layouts, and governance recommendations.", icon: Layers3, link: "/architect" }
];

function EmptyState({ heading, detail, action }: { heading: string; detail: string; action?: boolean }) {
  return <div className="flex min-h-[220px] flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-[#3a4658] bg-[#161d27] px-6 py-10 text-center">
    <Database size={23} className="text-[#7f97b4]" aria-hidden="true" />
    <p className="text-sm font-medium text-[#d5dfed]">{heading}</p>
    <p className="max-w-md text-xs leading-5 text-[#91a1b6]">{detail}</p>
    {action && <a href={workspaceHref("/clean")} className="inline-flex items-center gap-2 rounded-md border border-[#375e96] bg-[#243e61] px-3 py-2 text-xs font-semibold text-[#c1dbfb] hover:bg-[#2c4b73]">
      Open Data Cleaner <ArrowRight size={13} />
    </a>}
  </div>;
}

export function App1() {
  const [overview, setOverview] = useState<StudioOverview>(emptyOverview);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");

  const refresh = useCallback(async (signal?: AbortSignal) => {
    setRefreshing(true);
    setError(null);
    try {
      const data = await fetchStudioOverview(signal);
      if (!signal?.aborted) setOverview(data);
    } catch (cause) {
      if (!signal?.aborted) setError(cause instanceof Error ? cause.message : "Unable to load workspace");
    } finally {
      if (!signal?.aborted) { setLoading(false); setRefreshing(false); }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  const dataset = overview.dataset;
  const missingPct = dataset?.missing_pct ?? null;
  const chartData = useMemo(
    () => overview.missing_by_column.filter(item => item.name.toLowerCase().includes(search.toLowerCase())).slice(0, 8),
    [overview.missing_by_column, search]
  );
  const metrics = [
    { label: "Total rows", value: numberOrDash(dataset?.rows), hint: "Rows in current dataset", icon: Database },
    { label: "Columns", value: numberOrDash(dataset?.columns), hint: "Fields available for analysis", icon: FileSpreadsheet },
    { label: "Missing values", value: missingPct === null ? "—" : missingPct.toFixed(2) + "%", hint: "Share of all dataset cells", icon: Activity },
    { label: "Exact duplicates", value: numberOrDash(dataset?.duplicate_rows), hint: "Potentially repeated records", icon: GitBranch }
  ];

  return <SidebarProvider>
    <App1Sidebar overview={overview} onRefresh={() => refresh()} />
    <SidebarInset>
      <header className="sticky top-0 z-30 flex h-16 items-center gap-3 border-b border-[#303846] bg-[#171d27]/95 px-4 backdrop-blur sm:px-8">
        <SidebarTrigger />
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-[#edf1f8]">Workspace overview</p>
          <p className="hidden text-[11px] text-[#9aa9bc] sm:block">Data engineering · Quality · Analytics · Architecture</p>
        </div>
        <div className="ml-auto flex items-center gap-3">
          {dataset && <Badge variant="success"><CheckCircle2 className="mr-1 size-3" />Dataset connected</Badge>}
          <Button variant="secondary" size="sm" disabled={refreshing} onClick={() => void refresh()}
            aria-label="Refresh dashboard statistics">
            <RefreshCw className={"size-3.5 " + (refreshing ? "animate-spin" : "")} aria-hidden="true" />
            <span className="hidden sm:inline">Refresh</span>
          </Button>
        </div>
      </header>

      <div className="mx-auto flex w-full max-w-[1480px] flex-col gap-6 px-4 py-6 sm:px-8 sm:py-8">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <div className="mb-2 text-[11px] font-semibold uppercase tracking-[.14em] text-[#87a1c2]">Data workspace</div>
            <h1 className="text-2xl font-semibold tracking-tight text-[#f2f5fa] sm:text-[30px]">Your data, in one place.</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[#9daabc]">Understand data quality and move between cleaning, analysis, and architecture with a shared dataset.</p>
          </div>
          <a href={workspaceHref("/clean")} className="inline-flex h-10 items-center gap-2 rounded-md bg-[#3579dc] px-4 text-sm font-semibold text-white hover:bg-[#2c6bc5]">
            <FileSpreadsheet size={16}/> Open a dataset <ArrowRight size={14}/>
          </a>
        </div>

        {error && <div role="alert" className="rounded-lg border border-[#81504c] bg-[#402a2d] px-4 py-3 text-sm text-[#ffcdca]">{error}</div>}
        {loading && <p role="status" className="text-xs text-[#9eacc0]">Loading your workspace…</p>}
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {metrics.map(metric => {
            const Icon = metric.icon;
            return <Card key={metric.label} className="min-w-0">
              <CardHeader className="flex flex-row items-center justify-between pb-1">
                <CardTitle className="text-xs font-medium text-[#b0bdce]">{metric.label}</CardTitle>
                <Icon size={17} className="text-[#8295af]" aria-hidden="true"/>
              </CardHeader>
              <CardContent>
                <p className="text-[28px] font-semibold tracking-tight tabular-nums text-[#f4f6fc]">{metric.value}</p>
                <p className="mt-1 text-xs text-[#8e9db0]">{metric.hint}</p>
              </CardContent>
            </Card>;
          })}
        </div>

        {overview.latest_cleaning_run && (
          <Card>
            <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
              <div>
                <CardTitle className="text-base">Latest cleaning run</CardTitle>
                <CardDescription>Actual execution status from your current session</CardDescription>
              </div>
              <Badge variant={overview.latest_cleaning_run.status === "failed" ? "outline" : overview.latest_cleaning_run.review_required_steps ? "default" : "success"}>
                {overview.latest_cleaning_run.status === "failed" ? "Failed" : overview.latest_cleaning_run.review_required_steps ? "Review pending" : "Validated"}
              </Badge>
            </CardHeader>
            <CardContent className="space-y-4">
              <div>
                <p className="text-sm font-semibold text-[#edf2fa]">{overview.latest_cleaning_run.headline}</p>
                <p className="mt-1 text-xs leading-5 text-[#9dabbe]">{overview.latest_cleaning_run.description}</p>
              </div>
              {overview.latest_cleaning_run.date_contract && (
                <div className="rounded-md border border-[#303846] bg-[#161e29] px-3 py-2.5 text-xs text-[#b2bfd0]" role="status">
                  <p className="font-semibold text-[#edf2fa]">
                    Date check: {overview.latest_cleaning_run.date_contract.column} · {overview.latest_cleaning_run.date_contract.format}
                  </p>
                  <p className="mt-1">
                    {overview.latest_cleaning_run.date_contract.valid_rows} valid ·
                    {" "}{overview.latest_cleaning_run.date_contract.invalid_rows} invalid ·
                    {" "}{overview.latest_cleaning_run.date_contract.missing_rows} missing
                  </p>
                  <p className="mt-1">
                    {overview.latest_cleaning_run.date_contract.status === "valid"
                      ? "Declared source date format validated. See approved edits separately."
                      : overview.latest_cleaning_run.date_contract.status === "no_values"
                        ? "No populated source date values to validate."
                        : "Source date contract violations need review. See approved edits separately."}
                  </p>
                </div>
              )}
              {overview.latest_cleaning_run.planner_status && (
                <div role="status" className="rounded-md border border-[#303846] bg-[#161e29] px-3 py-2.5 text-xs text-[#b2bfd0]">
                  <p className="font-semibold text-[#edf2fa]">Planner: {overview.latest_cleaning_run.planner_status.mode === "ai" ? "AI recommendations" : "Deterministic rules"}</p>
                  <p className="mt-1">{overview.latest_cleaning_run.planner_status.requested_ai
                    ? overview.latest_cleaning_run.planner_status.mode === "ai" ? "Metadata-only AI request." : "Configured AI unavailable or invalid; deterministic fallback used."
                    : "No AI request made."}</p>
                  {overview.latest_cleaning_run.planner_status.diagnostic && <p className="mt-1">{overview.latest_cleaning_run.planner_status.diagnostic.replaceAll("_", " ")} · {overview.latest_cleaning_run.planner_status.elapsed_ms} ms</p>}
                  {!!(overview.latest_cleaning_run.planner_status.omitted_steps + overview.latest_cleaning_run.planner_status.omitted_issues + overview.latest_cleaning_run.planner_status.omitted_checks) &&
                    <p className="mt-1">Plan limit: {overview.latest_cleaning_run.planner_status.omitted_steps} steps, {overview.latest_cleaning_run.planner_status.omitted_issues} issues and {overview.latest_cleaning_run.planner_status.omitted_checks} checks omitted.</p>}
                </div>
              )}
              {(overview.latest_cleaning_run.business_contracts ?? []).map(check => (
                <div key={check.rule_id} className="rounded-md border border-[#303846] bg-[#161e29] px-3 py-2.5 text-xs text-[#b2bfd0]" role="status">
                  <p className="font-semibold text-[#edf2fa]">{check.title}: {check.column}</p>
                  <p className="mt-1">{check.detail}</p>
                  <p className="mt-1">{check.valid_rows} conforming · {check.invalid_rows} violations · {check.missing_rows} {check.rule_id === "business-key-v1" ? "rows with missing key components" : "actual nulls"}</p>
                  {check.duplicate_groups !== undefined && <p className="mt-1">{check.duplicate_groups} repeated key groups · {check.duplicate_key_rows} participating rows · {check.extra_occurrences} additional occurrences. No rows removed.</p>}
                  {check.below_minimum !== undefined && <p className="mt-1">{check.below_minimum} below minimum · {check.above_maximum} above maximum · {check.unparseable_rows} nonnumeric or unverifiable. No clipping.</p>}
                  {!!check.candidate_rows && <p className="mt-1">{check.candidate_rows} candidates (preview only)</p>}
                  {check.placeholder_rows !== undefined && <p className="mt-1">{check.placeholder_rows} declared placeholders · {check.undeclared_blank_rows ?? 0} undeclared blanks</p>}
                  <p className="mt-1">{check.status === "violations" ? "Rule violations detected." : check.status === "no_values" ? "No populated values to check." : "Declared check passed."} Source check, before reviewed edits.</p>
                </div>
              ))}
              {overview.latest_cleaning_run.spreadsheet_risk_detected && (
                <p role="status" className="rounded-md border border-[#5d4b30] bg-[#2c281f] px-3 py-2 text-xs text-[#f1d5a2]">
                  Spreadsheet-formula-like text was detected. The output was saved as Parquet to preserve the data without exposing a spreadsheet formula.
                </p>
              )}
              {overview.latest_cleaning_run.resource_usage && <p className="text-xs text-[#9baabc]">Bounded in-memory processing · {overview.latest_cleaning_run.resource_usage.rows} rows · {overview.latest_cleaning_run.resource_usage.dataframe_bytes} dataframe bytes.</p>}
              {overview.latest_cleaning_run.output_format && (
                <p className="text-xs text-[#9baabc]">
                  Validated export: {overview.latest_cleaning_run.output_format.toUpperCase()}
                </p>
              )}
              <div className="grid grid-cols-3 gap-3 rounded-lg border border-[#303846] bg-[#161e29] p-3">
                {[
                  { label: "Applied", count: overview.latest_cleaning_run.applied_steps },
                  { label: "Need review", count: overview.latest_cleaning_run.review_required_steps },
                  { label: "Failed", count: overview.latest_cleaning_run.failed_steps }
                ].map(item => (
                  <div key={item.label} className="min-w-0">
                    <p className="text-lg font-semibold tabular-nums text-[#edf2fa]">{item.count}</p>
                    <p className="text-[11px] text-[#9baabc]">{item.label}</p>
                  </div>
                ))}
              </div>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <p className="text-[11px] text-[#9baabc]">
                  {overview.latest_cleaning_run.converted_cells ?? 0} values safely converted ·
                  {overview.latest_cleaning_run.approved_cells ?? 0} explicitly reviewed cell edits ·
                  Business quality not rated.
                </p>
                <div className="flex flex-wrap items-center gap-3">
                  {(overview.studio_access?.can_review ?? true) && (overview.latest_cleaning_run.can_approve || overview.latest_cleaning_run.can_rollback) && (
                    <a href={workspaceHref("/clean/review")} className="inline-flex items-center gap-1.5 rounded-md border border-[#365b91] bg-[#243e61] px-3 py-2 text-xs font-semibold text-[#d9e9ff] hover:bg-[#304e74]">
                      {overview.latest_cleaning_run.can_rollback ? "Review history / restore" : `Review ${overview.latest_cleaning_run.reviewable_steps ?? 0} eligible rule(s)`}
                      <ArrowRight size={13} aria-hidden="true"/>
                    </a>
                  )}
                  <a href={workspaceHref("/clean")} className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#91befa] hover:text-[#dceaff]">
                    Open Data Cleaner <ArrowRight size={13} aria-hidden="true"/>
                  </a>
                </div>
              </div>
            </CardContent>
          </Card>
        )}

        {overview.studio_access && <p className="text-xs text-[#b2bfd0]">{overview.studio_access.mode === "authenticated" ? `Signed in as ${overview.studio_access.account} · ${overview.studio_access.role}` : "Local anonymous session"} · {overview.studio_access.can_review ? "Review and rollback permitted" : "Review and rollback unavailable"}</p>}
        <Card><CardHeader><CardTitle className="text-base">Large dataset validation</CardTitle><CardDescription>Disk-backed CSV and TSV validation and reviewed correction previews.</CardDescription></CardHeader><CardContent className="space-y-2">
          {overview.latest_stream_scan && <p className="text-xs text-[#b2bfd0]">{overview.latest_stream_scan.rows} rows scanned · {overview.latest_stream_scan.quarantine_rows} flagged rows. <a className="underline" href={workspaceHref("/clean/large/report")}>Download quarantine index</a></p>}
          {overview.latest_cleaner_job && <p className="text-xs text-[#b2bfd0]">Latest {overview.latest_cleaner_job.kind === "correction_preview" ? "correction preview" : "queued scan"}: {overview.latest_cleaner_job.state}{overview.latest_cleaner_job.kind === "correction_preview" && overview.latest_cleaner_job.result ? overview.latest_cleaner_job.result.approved ? " · approved output" : " · private preview" : ""} · {overview.latest_cleaner_job.rows_processed} rows processed{overview.latest_cleaner_job.artifacts_retired ? " · artifacts expired" : ""}</p>}
          <div className="flex flex-wrap gap-3"><a className="text-xs font-semibold text-[#91befa]" href={workspaceHref("/clean/large")}>Open large dataset validation</a><a className="text-xs font-semibold text-[#91befa]" href={workspaceHref("/clean/jobs")}>View job progress</a></div>
        </CardContent></Card>

        <div className="grid min-w-0 gap-5 xl:grid-cols-[minmax(0,1.65fr)_minmax(300px,1fr)]">
          <Card className="min-w-0">
            <CardHeader className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <CardTitle className="text-base">Data completeness overview</CardTitle>
                <CardDescription>Missing entries by column in your current dataset</CardDescription>
              </div>
              {dataset && <Badge variant="outline">Live dataset metrics</Badge>}
            </CardHeader>
            <CardContent>
              {!dataset || dataset.rows === null ? (
                <EmptyState heading={dataset ? "Quality profile unavailable" : "No dataset selected"}
                  detail={overview.message || "Upload a CSV, Excel, JSON, or Parquet file in Data Cleaner to populate this overview."} action={!dataset}/>
              ) : <>
                <div className="mb-5 flex items-center justify-between gap-3 border-b border-[#303947] pb-4">
                  <p className="text-xs text-[#9fb0c3]">Data completeness</p>
                  <p className="text-xs font-semibold tabular-nums text-[#d9e7f6]">{(100 - (missingPct ?? 0)).toFixed(2)}%</p>
                </div>
                <Progress value={100 - (missingPct ?? 0)} label="Dataset completeness" className="mb-6" />
                <label className="mb-3 flex items-center gap-2 rounded-md border border-[#354052] bg-[#151c27] px-3 py-2 text-[#8396ad]">
                  <Search size={15} aria-hidden="true"/>
                  <input value={search} onChange={event => setSearch(event.target.value)} placeholder="Filter columns"
                    aria-label="Filter chart columns" className="w-full min-w-0 bg-transparent text-xs text-[#edf1f6] outline-none placeholder:text-[#738399]"/>
                </label>
                {chartData.some(item => item.missing > 0) ? <div className="h-[275px] w-full" role="img" aria-label="Bar chart of missing values by column">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={chartData} layout="vertical" margin={{ top: 5, right: 16, left: 0, bottom: 2 }}>
                      <CartesianGrid horizontal={false} stroke="#344153" strokeDasharray="3 3" />
                      <XAxis type="number" allowDecimals={false} tick={{ fill: "#94a6bd", fontSize: 11 }} axisLine={false} tickLine={false} />
                      <YAxis dataKey="name" type="category" width={118} tick={{ fill: "#b9c5d5", fontSize: 11 }} tickLine={false} axisLine={false} />
                      <Tooltip cursor={{ fill: "#252f3d" }} contentStyle={{ background: "#182131", border: "1px solid #3a495c", borderRadius: 8, color: "#e8eef7", fontSize: 12 }} />
                      <Bar dataKey="missing" name="Missing values" fill="#5b9cf0" radius={[0, 4, 4, 0]} maxBarSize={18}/>
                    </BarChart>
                  </ResponsiveContainer>
                </div> : search && chartData.length === 0 ? <EmptyState heading="No matching columns" detail="Try another column name or clear the filter." /> : <div className="flex min-h-[170px] flex-col items-center justify-center gap-2 text-center">
                  <CheckCircle2 size={24} className="text-[#70c9ac]" aria-hidden="true"/>
                  <p className="text-sm font-medium">No missing entries in the profiled columns</p>
                  <p className="text-xs text-[#8e9baf]">This does not guarantee that all values are valid.</p>
                </div>}
              </>}
            </CardContent>
          </Card>

          <Card className="min-w-0">
            <CardHeader><CardTitle className="text-base">Current dataset</CardTitle>
              <CardDescription>Session-scoped source information</CardDescription></CardHeader>
            <CardContent className="space-y-4">
              {dataset ? <>
                <div className="flex items-start gap-3 rounded-lg border border-[#344050] bg-[#202a38] p-4">
                  <FileSpreadsheet className="mt-0.5 shrink-0 text-[#72a5ed]" size={20} aria-hidden="true" />
                  <div className="min-w-0">
                    <p className="break-all text-sm font-semibold text-[#e8eef8]">{dataset.name}</p>
                    <p className="mt-1 text-xs text-[#9cacc0]">{dataset.format || "Unknown type"} · {dataset.size_kb === null ? "Size unavailable" : dataset.size_kb.toLocaleString() + " KB"}</p>
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div className="rounded-lg border border-[#313c4b] p-3"><p className="text-[11px] text-[#93a2b6]">Rows</p><p className="mt-1 text-lg font-semibold tabular-nums">{numberOrDash(dataset.rows)}</p></div>
                  <div className="rounded-lg border border-[#313c4b] p-3"><p className="text-[11px] text-[#93a2b6]">Columns</p><p className="mt-1 text-lg font-semibold tabular-nums">{numberOrDash(dataset.columns)}</p></div>
                </div>
                {overview.message && <p className="text-xs leading-5 text-[#c3ab84]">{overview.message}</p>}
              </> : <EmptyState heading="No active dataset" detail="Your latest uploaded dataset will appear here." action />}
              <a href={workspaceHref("/shared-dataset")} className="inline-flex items-center gap-2 text-xs font-medium text-[#92bdfb] hover:text-white">
                View shared dataset details <ArrowRight size={13} />
              </a>
            </CardContent>
          </Card>
        </div>

        <section aria-labelledby="workspaces-heading">
          <div className="mb-4 flex items-baseline justify-between gap-3">
            <div><h2 id="workspaces-heading" className="text-base font-semibold">Workspaces</h2>
            <p className="mt-1 text-xs text-[#99a6ba]">Continue your workflow without switching products.</p></div>
          </div>
          <div className="grid gap-4 md:grid-cols-3">
            {workflows.map(item => {
              const Icon = item.icon;
              return <a key={item.title} href={workspaceHref(item.link)} className="group min-w-0 rounded-xl border border-[#303846] bg-[#1a202b] p-5 transition-colors hover:border-[#5476ab] hover:bg-[#202939]">
                <div className="mb-4 flex items-center justify-between">
                  <span className="flex size-9 items-center justify-center rounded-lg border border-[#365270] bg-[#233752] text-[#8db9ed]"><Icon size={18}/></span>
                  <ArrowRight size={16} className="text-[#7f91a9] transition-transform group-hover:translate-x-1 group-hover:text-[#c4dcff]"/>
                </div>
                <h3 className="text-sm font-semibold text-[#e8eef8]">{item.title}</h3>
                <p className="mt-2 text-xs leading-5 text-[#96a6b9]">{item.description}</p>
              </a>;
            })}
          </div>
        </section>

        <Card>
          <CardHeader><CardTitle className="text-base">Generated reports</CardTitle>
            <CardDescription>Availability is based on reports saved in this browser session.</CardDescription></CardHeader>
          <CardContent>
            <div className="grid gap-3 sm:grid-cols-2">
              <a href={workspaceHref("/analysis-report")} className="flex items-center justify-between rounded-lg border border-[#354052] bg-[#1c2634] px-4 py-3 hover:border-[#5579ad]">
                <span className="flex items-center gap-2 text-sm"><BarChart3 size={16} className="text-[#90b9ed]"/>Analysis report</span>
                <Badge variant={overview.latest_analysis_available ? "success" : "muted"}>{overview.latest_analysis_available ? "Available" : "Not generated"}</Badge>
              </a>
              <a href={workspaceHref("/architecture-report")} className="flex items-center justify-between rounded-lg border border-[#354052] bg-[#1c2634] px-4 py-3 hover:border-[#5579ad]">
                <span className="flex items-center gap-2 text-sm"><Layers3 size={16} className="text-[#90b9ed]"/>Architecture report</span>
                <Badge variant={overview.latest_architecture_available ? "success" : "muted"}>{overview.latest_architecture_available ? "Available" : "Not generated"}</Badge>
              </a>
            </div>
          </CardContent>
        </Card>

        <footer className="pb-3 text-[11px] text-[#8797ac]">AI Data Engineer Studio 2.0 · Real session metrics, no fabricated dashboard statistics. {overview.updated_at && "Last state update: " + overview.updated_at}</footer>
      </div>
    </SidebarInset>
  </SidebarProvider>;
}

export default App1;
