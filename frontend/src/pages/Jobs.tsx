import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Download, ServerCog, XCircle } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { CleanerJob, JobsResponse } from "@/lib/types";
import { useJobs } from "@/hooks/queries";
import {
  Alert, Badge, Button, EmptyState, Field, Input, PageHeader, Panel, PanelBody, PanelHeader,
  Select, Skeleton, type Tone
} from "@/components/ui/primitives";
import { Dropzone } from "@/components/ui/Dropzone";
import { fmtBytesKb, fmtInt, fmtWhen, humanize } from "@/lib/format";

const stateTone = (state: string): Tone =>
  state === "succeeded" ? "ok" : state === "failed" ? "bad" :
  state === "running" ? "brand" : state === "cancelled" ? "neutral" : "warn";

function ScanForm({ limits, busy, onSubmit }: {
  limits: JobsResponse["limits"]; busy: boolean; onSubmit: (form: FormData) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState("");
  return (
    <form className="space-y-4" noValidate onSubmit={e => {
      e.preventDefault();
      if (!file) { setError("Choose a CSV or TSV file to scan."); return; }
      const data = new FormData(e.currentTarget);
      const out = new FormData();
      out.set("dataset", file);
      for (const key of ["separator", "text_encoding", "business_keys", "range_column", "range_min", "range_max"]) {
        out.set(key, String(data.get(key) ?? "").trim());
      }
      setError("");
      onSubmit(out);
    }}>
      <Dropzone file={file} onFile={f => { setFile(f); setError(""); }} disabled={busy}
        hint={`CSV or TSV only, up to ${fmtBytesKb(limits.file_bytes / 1024)} and ${fmtInt(limits.rows)} rows`} />
      {error && <p role="alert" className="text-xs text-bad">{error}</p>}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Column separator" htmlFor="separator">
          <Select id="separator" name="separator" defaultValue=",">
            <option value=",">Comma</option><option value=";">Semicolon</option>
            <option value="|">Pipe</option><option value="tab">Tab</option>
          </Select>
        </Field>
        <Field label="Text encoding" htmlFor="job_encoding">
          <Select id="job_encoding" name="text_encoding" defaultValue="utf-8-sig">
            <option value="utf-8-sig">UTF-8</option><option value="latin-1">Latin-1</option>
          </Select>
        </Field>
        <Field className="sm:col-span-2" label="Business key columns" htmlFor="business_keys"
          hint='JSON array of column names, for example ["order_id"]. Rows that repeat a key are flagged, never deleted.'>
          <Input id="business_keys" name="business_keys" className="font-mono text-xs" placeholder='["order_id"]' />
        </Field>
        <Field label="Range check column" htmlFor="range_column"><Input id="range_column" name="range_column" placeholder="amount" /></Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Minimum" htmlFor="range_min"><Input id="range_min" name="range_min" inputMode="decimal" placeholder="0" /></Field>
          <Field label="Maximum" htmlFor="range_max"><Input id="range_max" name="range_max" inputMode="decimal" placeholder="10000" /></Field>
        </div>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-lg text-xs leading-5 text-muted">Scans read the file and report problems. They never modify data and never replace your active dataset.</p>
        <Button type="submit" variant="primary" disabled={busy}>{busy ? "Queueing…" : "Queue scan"}</Button>
      </div>
    </form>
  );
}

function JobCard({ job, reviewToken, canReview }: { job: CleanerJob; reviewToken: string; canReview: boolean }) {
  const qc = useQueryClient();
  const [confirmed, setConfirmed] = useState(false);
  const refresh = () => qc.invalidateQueries({ queryKey: ["jobs"] });
  const cancel = useMutation({
    mutationFn: () => api.cancelJob(job.id),
    onSuccess: async () => { await refresh(); toast.success("Cancellation requested. The job stops at its next safe checkpoint."); },
    onError: (e: Error) => toast.error(e.message)
  });
  const approve = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.set("output_hash", job.result?.output_sha256 ?? "");
      form.set("review_token", reviewToken);
      form.set("confirm", "yes");
      return api.approveJob(job.id, form);
    },
    onSuccess: async () => { await refresh(); toast.success("Preview approved. The Parquet file is now available to download."); },
    onError: (e: Error) => toast.error(e.message)
  });

  const result = job.result;
  const isCorrection = job.kind === "correction_preview";
  const active = job.state === "queued" || job.state === "running";
  const approvable = canReview && isCorrection && result && !result.approved &&
    Boolean((result.duplicate_rows_removed ?? 0) || (result.filled_cells ?? 0));

  return (
    <Panel>
      <PanelHeader
        title={<>{isCorrection ? "Correction preview" : "Validation scan"} <code className="num text-xs text-muted">{job.id.slice(0, 8)}</code></>}
        description={`${humanize(job.stage)} · ${fmtInt(job.rows_processed)} rows processed · attempt ${job.attempt} · updated ${fmtWhen(job.updated_at)}`}
        actions={<Badge tone={stateTone(job.state)}>{humanize(job.state)}</Badge>} />
      <PanelBody className="space-y-4">
        {job.cancel_requested && active && <Alert tone="warn">Cancellation requested. The worker stops at its next safe checkpoint.</Alert>}
        {job.error && <Alert tone="bad" title="This job did not finish">{job.error}</Alert>}
        {job.artifacts_retired ? (
          <Alert tone="info" title="Files expired under the retention policy">
            The job and approval history are kept, but its downloads and approvals are no longer available.
          </Alert>
        ) : result ? (
          <>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {(isCorrection
                ? [["Original rows", result.rows], ["Candidate rows", result.output_rows],
                   ["Duplicates removed in preview", result.duplicate_rows_removed], ["Empty fields filled in preview", result.filled_cells]]
                : [["Rows scanned", result.rows], ["Columns", result.columns],
                   ["Rows flagged", result.quarantine_rows], ["Empty cells", result.empty_cells]]
              ).map(([label, value]) => (
                <div key={String(label)} className="rounded-md border border-line bg-bg px-3 py-2.5">
                  <p className="text-2xs text-muted">{String(label)}</p>
                  <p className="num mt-0.5 text-lg font-medium">{fmtInt(value as number)}</p>
                </div>
              ))}
            </div>
            {!isCorrection && (result.key_check_enabled || result.range_check_enabled) && (
              <p className="text-xs leading-5 text-muted">
                {result.key_check_enabled && <>Duplicate keys: {fmtInt(result.duplicate_key_rows)} rows in {fmtInt(result.duplicate_groups)} groups. Missing keys: {fmtInt(result.missing_key_rows)} rows. </>}
                {result.range_check_enabled && <>Out-of-range values: {fmtInt(result.range_violations)} rows.</>}
              </p>
            )}
            {isCorrection && (
              <p className="text-xs leading-5 text-muted">
                Declared keys: {result.business_keys?.join(", ") || "none"}. {fmtInt(result.conflicting_key_groups)} conflicting key groups preserved.
                {result.fill_column && <> Empty fields in <code className="num">{result.fill_column}</code> become <code className="num">{result.fill_value}</code>.</>} All output fields stay text.
              </p>
            )}
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" onClick={() => { window.location.href = `/clean/jobs/${job.id}/report`; }}>
                <Download className="size-3.5" /> {isCorrection ? "Row-position change log" : "Quarantine index"}
              </Button>
              {result.approved && (
                <Button size="sm" variant="primary" onClick={() => { window.location.href = `/clean/jobs/${job.id}/output`; }}>
                  <Download className="size-3.5" /> Approved Parquet
                </Button>
              )}
            </div>
            {result.approved && <Alert tone="ok" title="Approved">Approved by {result.approved_by}. The original file and your active dataset are unchanged.</Alert>}
            {approvable && (
              <div className="space-y-3 rounded-md border border-warn/40 bg-warn/5 p-4">
                <p className="text-xs leading-5">This candidate is private until approved. Download the change log first; approval releases this exact file and nothing else.</p>
                <label className="flex cursor-pointer items-start gap-3 text-sm">
                  <input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} className="mt-0.5 size-4 accent-[hsl(var(--brand))]" />
                  I reviewed the rules and change log and approve releasing this candidate.
                </label>
                <Button variant="primary" size="sm" disabled={!confirmed || approve.isPending} onClick={() => approve.mutate()}>
                  {approve.isPending ? "Approving…" : "Approve and release Parquet"}
                </Button>
              </div>
            )}
          </>
        ) : active ? <Skeleton className="h-16 w-full" /> : null}
        {active && !job.cancel_requested && (
          <Button size="sm" variant="danger" disabled={cancel.isPending} onClick={() => cancel.mutate()}>
            <XCircle className="size-3.5" /> {cancel.isPending ? "Cancelling…" : "Cancel this job"}
          </Button>
        )}
      </PanelBody>
    </Panel>
  );
}

export default function Jobs() {
  const qc = useQueryClient();
  const { data, isLoading, isError, error } = useJobs();
  const enqueue = useMutation({
    mutationFn: api.enqueueJob,
    onSuccess: async () => { await qc.invalidateQueries({ queryKey: ["jobs"] }); toast.success("Scan queued. Progress updates here while the worker runs."); }
  });
  const jobs = data?.jobs ?? [];
  const waiting = jobs.some(j => j.state === "queued");

  return (
    <>
      <PageHeader title="Large file scans" description="Queue read-only validation of files too large to clean in one request. Jobs run in a separate worker and never change your data." />
      <div className="space-y-6">
        {isError && <Alert tone="bad" title="Jobs could not be loaded">{(error as Error).message}</Alert>}
        <Panel>
          <PanelHeader title="Queue a scan" description="Counts rows, columns, empty cells, duplicate keys and out-of-range values, then gives you an index of the flagged rows." />
          <PanelBody>
            {data ? <ScanForm limits={data.limits} busy={enqueue.isPending} onSubmit={f => enqueue.mutate(f)} /> : <Skeleton className="h-56" />}
          </PanelBody>
        </Panel>
        {enqueue.isError && <Alert tone="bad" title="The job was not queued">{(enqueue.error as Error).message}</Alert>}
        {waiting && (
          <Alert tone="info" title="Waiting for a worker">
            Jobs stay queued until a worker runs. Start one with <code className="num">python -m engineer_runtime.cleaner_jobs</code> in the project root.
          </Alert>
        )}
        {isLoading ? <Skeleton className="h-40" /> : jobs.length === 0 ? (
          <EmptyState icon={ServerCog} title="No scans queued yet">Queued scans appear here with their progress, results and downloads.</EmptyState>
        ) : jobs.map(job => (
          <JobCard key={job.id} job={job} reviewToken={data?.review_token ?? ""} canReview={Boolean(data?.can_review)} />
        ))}
      </div>
    </>
  );
}
