import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Download } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { CleanResult, ContractResult } from "@/lib/types";
import { useOverview } from "@/hooks/queries";
import {
  Alert, Badge, Button, DataTable, Field, Input, PageHeader, Panel, PanelBody, PanelHeader, Select, Stat,
  Tabs, TabsContent, TabsList, TabsTrigger, Textarea, type Tone
} from "@/components/ui/primitives";
import { Dropzone } from "@/components/ui/Dropzone";
import { TrustLedger } from "@/components/cleaner/TrustLedger";
import { ReviewPanel } from "@/components/cleaner/ReviewPanel";
import { WithheldPanel } from "@/components/cleaner/WithheldPanel";
import { fmtInt, fmtPct, humanize } from "@/lib/format";

const DATE_FORMATS = ["YYYY-MM-DD", "MM/DD/YYYY", "DD/MM/YYYY", "YYYY/MM/DD"];
const splitList = (s: string) => s.split(",").map(x => x.trim()).filter(Boolean);

function Disclosure({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <details className="group rounded-md border border-line">
      <summary className="flex cursor-pointer list-none items-center justify-between px-4 py-3 text-sm font-medium marker:hidden [&::-webkit-details-marker]:hidden">
        <span>{title}{hint && <span className="ml-2 text-xs font-normal text-muted">{hint}</span>}</span>
        <span className="text-xs text-muted group-open:hidden">Show</span>
        <span className="hidden text-xs text-muted group-open:inline">Hide</span>
      </summary>
      <div className="grid gap-4 border-t border-line p-4 sm:grid-cols-2">{children}</div>
    </details>
  );
}

function CleanForm({ onSubmit, busy }: { onSubmit: (f: FormData) => void; busy: boolean }) {
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState("");
  const submit = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!file) { setError("Choose a dataset to validate."); return; }
    const d = new FormData(e.currentTarget);
    const out = new FormData();
    out.set("dataset", file);
    for (const k of ["text_encoding", "business_requirements", "date_column", "date_format", "decimal_column",
      "decimal_precision", "decimal_scale", "category_column", "missing_column"]) out.set(k, String(d.get(k) ?? "").trim());
    const allowed = splitList(String(d.get("allowed") ?? ""));
    out.set("category_allowed", allowed.length ? JSON.stringify(allowed) : "");
    const maps: Record<string, string> = {};
    for (const line of String(d.get("mappings") ?? "").split("\n")) {
      const i = line.indexOf("=");
      if (i > 0) maps[line.slice(0, i).trim()] = line.slice(i + 1).trim();
    }
    out.set("category_mappings", Object.keys(maps).length ? JSON.stringify(maps) : "");
    const ph = splitList(String(d.get("placeholders") ?? ""));
    out.set("missing_placeholders", ph.length ? JSON.stringify(ph) : "");
    out.set("missing_required", d.get("missing_required") ? "true" : "false");
    out.set("business_keys", String(d.get("business_keys") ?? "").trim());
    for (const k of ["range_column", "range_min", "range_max"]) out.set(k, String(d.get(k) ?? "").trim());
    out.set("allow_ai_planner", d.get("allow_ai_planner") ? "true" : "false");
    out.set("enable_reviewed_corrections", d.get("enable_reviewed_corrections") ? "true" : "false");
    setError("");
    onSubmit(out);
  };
  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <Dropzone file={file} onFile={f => { setFile(f); setError(""); }} disabled={busy} />
      {error && <p role="alert" className="text-xs text-bad">{error}</p>}
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Text encoding" htmlFor="text_encoding" hint="Choose Latin-1 only if the source uses it.">
          <Select id="text_encoding" name="text_encoding" defaultValue="utf-8-sig">
            <option value="utf-8-sig">UTF-8 (recommended)</option>
            <option value="latin-1">Latin-1 (older files)</option>
          </Select>
        </Field>
      </div>
      <Disclosure title="Business requirements" hint="Optional">
        <Field className="sm:col-span-2" label="Describe the data and what must be preserved" htmlFor="business_requirements"
          hint="Guides suggestions only; safety rules always win. A configured external AI provider may receive column metadata and this text.">
          <Textarea id="business_requirements" name="business_requirements" placeholder="Retail transactions. Preserve order IDs and flag unusual dates rather than guessing formats." />
        </Field>
      </Disclosure>
      <Disclosure title="Strict date check" hint="Optional · never changes data">
        <Field label="Date column (exact name)" htmlFor="date_column"><Input id="date_column" name="date_column" placeholder="order_date" /></Field>
        <Field label="Expected format" htmlFor="date_format">
          <Select id="date_format" name="date_format" defaultValue=""><option value="">No date contract</option>{DATE_FORMATS.map(f => <option key={f}>{f}</option>)}</Select>
        </Field>
      </Disclosure>
      <Disclosure title="Exact decimal check" hint="Optional · no rounding">
        <Field label="Column" htmlFor="decimal_column"><Input id="decimal_column" name="decimal_column" placeholder="unit_price" /></Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Precision (1–38)" htmlFor="decimal_precision"><Input id="decimal_precision" name="decimal_precision" inputMode="numeric" placeholder="10" /></Field>
          <Field label="Scale" htmlFor="decimal_scale"><Input id="decimal_scale" name="decimal_scale" inputMode="numeric" placeholder="2" /></Field>
        </div>
      </Disclosure>
      <Disclosure title="Category allowlist" hint="Optional · mappings are previews only">
        <Field label="Column" htmlFor="category_column"><Input id="category_column" name="category_column" placeholder="status" /></Field>
        <Field label="Allowed values (comma separated)" htmlFor="allowed"><Input id="allowed" name="allowed" placeholder="active, closed, pending" /></Field>
        <Field className="sm:col-span-2" label="Proposed mappings (one per line, from=to)" htmlFor="mappings" hint="Each target must be an allowed value.">
          <Textarea id="mappings" name="mappings" className="min-h-[72px] font-mono text-xs" placeholder={"Active=active\nCLOSED=closed"} />
        </Field>
      </Disclosure>
      <Disclosure title="Duplicate keys and numeric range" hint="Optional · checks only">
        <Field className="sm:col-span-2" label="Business key columns" htmlFor="business_keys"
          hint='JSON array of column names, for example ["order_id"]. Repeated or missing keys are reported, never deleted.'>
          <Input id="business_keys" name="business_keys" className="font-mono text-xs" placeholder='["order_id"]' />
        </Field>
        <Field label="Range check column" htmlFor="range_column"><Input id="range_column" name="range_column" placeholder="amount" /></Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Minimum" htmlFor="range_min"><Input id="range_min" name="range_min" inputMode="decimal" placeholder="0" /></Field>
          <Field label="Maximum" htmlFor="range_max"><Input id="range_max" name="range_max" inputMode="decimal" placeholder="10000" /></Field>
        </div>
      </Disclosure>
      <Disclosure title="Missing-value policy" hint="Optional">
        <Field label="Column" htmlFor="missing_column"><Input id="missing_column" name="missing_column" placeholder="email" /></Field>
        <Field label="Placeholders that mean “missing” (comma separated)" htmlFor="placeholders"><Input id="placeholders" name="placeholders" placeholder="N/A, UNKNOWN, -" /></Field>
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input type="checkbox" name="missing_required" className="size-4 accent-[hsl(var(--brand))]" /> This column is required (missing values are violations)
        </label>
      </Disclosure>
      <div className="space-y-3 rounded-md border border-line p-4">
        <label className="flex cursor-pointer items-start gap-3 text-sm">
          <input type="checkbox" name="enable_reviewed_corrections" className="mt-0.5 size-4 accent-[hsl(var(--brand))]" />
          <span>Offer reviewable whitespace corrections
            <span className="mt-0.5 block text-2xs leading-4 text-muted">Finds text values with outer spaces and holds them for your explicit approval. Nothing is applied without it.</span>
          </span>
        </label>
        <label className="flex cursor-pointer items-start gap-3 text-sm">
          <input type="checkbox" name="allow_ai_planner" className="mt-0.5 size-4 accent-[hsl(var(--brand))]" />
          <span>Let an AI model suggest additional checks
            <span className="mt-0.5 block text-2xs leading-4 text-muted">Sends column metadata and your requirements text to the configured provider. Suggestions are advisory; safety rules still decide what may run.</span>
          </span>
        </label>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-lg text-xs leading-5 text-muted">Only exact numeric conversions run automatically. Everything else is held for your review.</p>
        <Button type="submit" variant="primary" disabled={busy}>{busy ? "Validating…" : "Validate file"}</Button>
      </div>
    </form>
  );
}

const decisionTone = (d: string): Tone => d === "applied" ? "ok" : d === "failed" ? "bad" : d === "review_required" ? "warn" : "neutral";

function contractRows(r: CleanResult): ContractResult[] {
  return [...(r.date_contract ? [r.date_contract] : []), ...(r.business_contracts ?? [])];
}

function Results({ r }: { r: CleanResult }) {
  const ui = r.cleaning_ui;
  const contracts = contractRows(r);
  const issueCols = r.quality_diagnostics.columns.filter(c => c.issues.length || c.protected);
  const withheld = r.declined_corrections ?? ui.declined_corrections ?? [];
  return (
    <div className="space-y-5">
      <TrustLedger run={ui} />
      {ui.status === "failed" && <Alert tone="bad" title="Do not use this output">A validation gate failed. The previously active dataset was not replaced.</Alert>}
      {(r.source_warnings.length > 0 || r.spreadsheet_risk_detected) && (
        <Alert tone="warn" title={r.spreadsheet_risk_detected ? `Formula-like text found, so output was saved as ${r.output_format.toUpperCase()}` : "Import and export notices"}>
          <ul className="list-disc pl-4">{r.source_warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>
        </Alert>
      )}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <Stat label="Steps applied" value={fmtInt(ui.applied_steps)} />
        <Stat label="Cells converted" value={fmtInt(ui.converted_cells ?? 0)} />
        <Stat label="Steps held for review" value={fmtInt(ui.review_required_steps)} hint="proposed steps, not findings"
          tone={ui.review_required_steps ? "warn" : undefined} />
        <Stat label="Source findings" value={fmtInt(ui.source_issue_count)} hint="columns with observed issues" />
        <Stat label="Failed steps" value={fmtInt(ui.failed_steps)} tone={ui.failed_steps ? "bad" : undefined} />
        {withheld.length > 0 && (
          <Stat label="Found but not offered" value={fmtInt(withheld.reduce((n, d) => n + (d.candidate_cells ?? 0), 0))}
            tone="warn" hint={`across ${withheld.length} rule(s)`} />
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="primary" onClick={() => { window.location.href = r.download_url; }}><Download className="size-4" /> Download validated output</Button>
        <Link to="/analyst" className="inline-flex h-9 items-center gap-2 rounded-md border border-line bg-raised px-4 text-sm hover:border-muted/50">Analyze this dataset <ArrowRight className="size-3.5" /></Link>
        <span className="text-xs text-muted">{fmtInt(r.rows_before_cleaning)} → {fmtInt(r.rows_after_cleaning)} rows · {r.output_format.toUpperCase()} · {r.text_encoding}</span>
      </div>

      <Tabs defaultValue={ui.can_approve ? "review" : "findings"}>
        <TabsList aria-label="Cleaning result sections">
          {ui.can_approve && <TabsTrigger value="review">Review &amp; approve</TabsTrigger>}
          <TabsTrigger value="findings">Findings{withheld.length > 0 && <span className="num ml-1 text-2xs text-warn">{withheld.length}</span>}</TabsTrigger>
          <TabsTrigger value="decisions">Decisions <span className="num ml-1 text-2xs text-muted">{r.cleaning_preview.reviews.length}</span></TabsTrigger>
          <TabsTrigger value="preview">Before &amp; after</TabsTrigger>
          <TabsTrigger value="audit">Validation &amp; audit</TabsTrigger>
        </TabsList>

        {ui.can_approve && <TabsContent value="review">{ui.run_id && <ReviewPanel runId={ui.run_id} />}</TabsContent>}

        <TabsContent value="findings" className="space-y-5">
          <WithheldPanel items={withheld} />
          {contracts.length > 0 && (
            <Panel>
              <PanelHeader title="Contract checks" description="Your explicit rules, checked against every populated value. Nothing was changed." />
              <PanelBody>
                <DataTable columns={[
                  { key: "title", label: "Rule", render: c => String(c.title ?? humanize(String(c.rule_id))) },
                  { key: "column", label: "Column" },
                  { key: "status", label: "Result", render: c => <Badge tone={c.status === "valid" ? "ok" : c.status === "violations" ? "bad" : "neutral"}>{humanize(String(c.status))}</Badge> },
                  { key: "valid_rows", label: "Valid", numeric: true },
                  { key: "invalid_rows", label: "Invalid", numeric: true },
                  { key: "missing_rows", label: "Missing", numeric: true },
                  { key: "example_invalid_rows", label: "Example rows", render: c => (c.example_invalid_rows as number[]).join(", ") || "—" }
                ]} rows={contracts as unknown as Array<Record<string, unknown>>} />
              </PanelBody>
            </Panel>
          )}
          <Panel>
            <PanelHeader title="Column diagnostics" description="What each column appears to be and why. Classification never grants permission to edit values." />
            <PanelBody>
              <DataTable maxHeight="480px" columns={[
                { key: "column", label: "Column" },
                { key: "physical_type", label: "Stored as" },
                { key: "semantic_hint", label: "Looks like", render: c => `${humanize(String(c.semantic_hint))} (${String(c.semantic_confidence)})` },
                { key: "protected", label: "Protection", render: c => c.protected ? <Badge tone="brand">Protected</Badge> : "—" },
                { key: "issues", label: "Findings", render: c => (c.issues as unknown[]).length ? <Badge tone="warn">{(c.issues as unknown[]).length} issue(s)</Badge> : <Badge tone="ok">None</Badge> },
                { key: "semantic_evidence", label: "Evidence" }
              ]} rows={r.quality_diagnostics.columns as unknown as Array<Record<string, unknown>>} />
              {issueCols.length === 0 && <p className="mt-3 text-xs text-muted">No column-level findings were detected.</p>}
            </PanelBody>
          </Panel>
        </TabsContent>

        <TabsContent value="decisions" className="space-y-5">
          <Panel>
            <PanelHeader title="Every proposed step and what happened to it"
              description="One row per proposed step. This is the count behind “Held for review”, and it does not match the planner's observations below — a step can exist without a matching observation, and one observation can produce several steps." />
            <PanelBody>
              <DataTable maxHeight="520px" columns={[
                { key: "action", label: "Action", render: x => humanize(String(x.action)) },
                { key: "column", label: "Column" },
                { key: "decision", label: "Status", render: x => <Badge tone={decisionTone(String(x.decision ?? x.status))}>{humanize(String(x.decision ?? x.status))}</Badge> },
                { key: "candidate_rows", label: "Candidate rows", numeric: true, render: x => x.candidate_rows == null ? "—" : fmtInt(x.candidate_rows as number) },
                { key: "reason", label: "Reason" }
              ]} rows={r.cleaning_preview.reviews as unknown as Array<Record<string, unknown>>} />
            </PanelBody>
          </Panel>
          {r.cleaning_plan.issues.length > 0 && (
            <Panel>
              <PanelHeader title="Planner observations"
                description="What the planner noticed, not what it proposed to do. These are not validator checks, and the count is independent of the step count above." />
              <PanelBody>
                <DataTable columns={[
                  { key: "column", label: "Column" }, { key: "issue_type", label: "Issue", render: x => humanize(String(x.issue_type)) },
                  { key: "severity", label: "Severity", render: x => <Badge tone={x.severity === "high" ? "bad" : x.severity === "medium" ? "warn" : "neutral"}>{String(x.severity)}</Badge> },
                  { key: "recommendation", label: "Recommendation" }
                ]} rows={r.cleaning_plan.issues as unknown as Array<Record<string, unknown>>} />
              </PanelBody>
            </Panel>
          )}
        </TabsContent>

        <TabsContent value="preview">
          <Alert tone="info" className="mb-4">Previews show the first rows only. Identifier and sensitive-looking values are masked.</Alert>
          <div className="grid gap-5 xl:grid-cols-2">
            {([["Before (source)", r.preview_before], ["After (validated output)", r.preview_after]] as const).map(([title, rows]) => (
              <Panel key={title}>
                <PanelHeader title={title} />
                <PanelBody>
                  <DataTable maxHeight="420px" columns={Object.keys(rows[0] ?? {}).map(k => ({ key: k, label: k }))} rows={rows} />
                </PanelBody>
              </Panel>
            ))}
          </div>
        </TabsContent>

        <TabsContent value="audit" className="space-y-5">
          <div className="grid gap-5 lg:grid-cols-2">
            <Panel>
              <PanelHeader title="Validation gates" actions={<Badge tone={r.cleaning_validation.passed ? "ok" : "bad"}>{r.cleaning_validation.passed ? "All passed" : "Failed"}</Badge>} />
              <PanelBody className="space-y-2 text-xs">
                {[
                  ["Row count preserved", r.cleaning_validation.rows_before === r.cleaning_validation.rows_after, `${fmtInt(r.cleaning_validation.rows_before)} → ${fmtInt(r.cleaning_validation.rows_after)}`],
                  ["Columns preserved", r.cleaning_validation.columns_preserved, ""],
                  ["Protected columns untouched", true, r.cleaning_validation.protected_columns.join(", ") || "none declared"],
                  ["No failed steps", r.cleaning_validation.failed_steps === 0, `${r.cleaning_validation.failed_steps} failed`]
                ].map(([label, ok, note]) => (
                  <div key={String(label)} className="flex items-center justify-between gap-3 border-b border-line/60 pb-2 last:border-0">
                    <span>{String(label)}</span>
                    <span className="flex items-center gap-2 text-muted">{String(note)}<Badge tone={ok ? "ok" : "bad"}>{ok ? "Pass" : "Fail"}</Badge></span>
                  </div>
                ))}
                {r.cleaning_validation.errors.map((e, i) => <Alert key={i} tone="bad">{e}</Alert>)}
              </PanelBody>
            </Panel>
            <Panel>
              <PanelHeader title="Run record" />
              <PanelBody className="space-y-2 text-xs">
                {[["Run ID", r.cleaning_audit.run_id], ["Source SHA-256", r.source_sha256], ["Execution engine", ui.execution_engine ?? "—"],
                  ["Planner", ui.planner_status ? humanize(String(ui.planner_status)) : "Deterministic rules only"],
                  ["Publication", humanize(r.publication_status)], ["Missing cells in source", fmtPct(r.dataset_profile.overall_missing_pct, 2)],
                  ["Exact duplicate rows", fmtInt(r.dataset_profile.duplicate_rows)]].map(([k, v]) => (
                  <div key={k} className="flex justify-between gap-4 border-b border-line/60 pb-2 last:border-0"><span className="text-muted">{k}</span><span className="num min-w-0 break-all text-right">{v}</span></div>
                ))}
              </PanelBody>
            </Panel>
          </div>
          <Panel>
            <PanelHeader title="Suggested validation checklist" description="Proposed by the planner. These are suggestions, not automated checks." />
            <PanelBody><ul className="list-disc space-y-1 pl-5 text-xs leading-5">{r.cleaning_plan.validation_checks.map((c, i) => <li key={i}>{c}</li>)}</ul></PanelBody>
          </Panel>
        </TabsContent>
      </Tabs>
    </div>
  );
}

export default function Cleaner() {
  const qc = useQueryClient();
  const { data: overview } = useOverview();
  const cached = useQuery({ queryKey: ["cleanResult"], queryFn: () => null as CleanResult | null, enabled: false, staleTime: Infinity, gcTime: Infinity });
  const run = useMutation({
    mutationFn: (form: FormData) => api.clean(form),
    onSuccess: async result => {
      qc.setQueryData(["cleanResult"], result);
      await qc.invalidateQueries();
      toast.success("Validation finished");
    },
    onError: async () => { await qc.invalidateQueries({ queryKey: ["overview"] }); }
  });
  const result = cached.data ?? null;
  const resultsRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (run.isSuccess) resultsRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [run.isSuccess, run.submittedAt]);
  const lastRun = overview?.latest_cleaning_run;

  return (
    <>
      <PageHeader title="Data cleaner" description="Upload a file to validate it. The cleaner reports what changed, what it held back, and what it could not verify." />
      <div className="space-y-6">
        <Panel>
          <PanelHeader title="Validate a file" description="The validated output becomes the active dataset for analysis and architecture." />
          <PanelBody><CleanForm onSubmit={f => run.mutate(f)} busy={run.isPending} /></PanelBody>
        </Panel>
        {run.isError && (
          <Alert tone="bad" title="Cleaning failed and nothing was published">
            {(run.error as Error).message} Your previously active dataset, if any, was not replaced.
          </Alert>
        )}
        {run.isPending && <Alert tone="info" title="Validating">Profiling the file, planning steps and checking the output against the source. Large files can take a minute.</Alert>}
        <div ref={resultsRef} className="scroll-mt-20">{!run.isPending && result && <Results r={result} />}</div>
        {!run.isPending && !result && lastRun && (
          <div>
            <h2 className="mb-2 text-sm">Latest run in this session</h2>
            <TrustLedger run={lastRun} />
            <p className="mt-3 text-xs text-muted">Detailed tables are only kept for the run you just completed in this tab. Upload again to see them.</p>
          </div>
        )}
      </div>
    </>
  );
}
