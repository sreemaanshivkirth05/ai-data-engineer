import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { CleanResult, ReviewChoice } from "@/lib/types";
import { Alert, Badge, Button, DataTable, Panel, PanelBody, PanelHeader, Skeleton, Stat } from "@/components/ui/primitives";
import { Undo2 } from "lucide-react";
import { fmtInt, fmtWhen } from "@/lib/format";

const ACTION_TITLES: Record<string, string> = {
  trim_whitespace: "Trim outer spaces",
  map_declared_category: "Apply your category mapping",
  normalize_declared_date: "Normalize declared dates",
  cast_fixed_decimal: "Store as fixed decimal",
  replace_declared_placeholder: "Treat declared placeholders as missing"
};

function Choice({ choice, runId, token, disabled, onApply, busy }: {
  choice: ReviewChoice; runId: string; token: string; disabled: boolean; busy: boolean;
  onApply: (form: FormData) => void;
}) {
  const [confirmed, setConfirmed] = useState(false);
  const id = `confirm-${choice.fingerprint.slice(0, 12)}`;
  return (
    <Panel>
      <PanelHeader title={<>{ACTION_TITLES[choice.action] ?? "Apply correction"} in <span className="num">{choice.column}</span></>}
        description={`${fmtInt(choice.candidate_cells)} eligible cells. Protected fields and formula-like values cannot be edited by this rule.`}
        actions={<Badge tone="warn">Needs your approval</Badge>} />
      <PanelBody className="space-y-4">
        <DataTable empty="No examples available."
          columns={[
            { key: "row", label: "Data row", numeric: true },
            { key: "before", label: "Before (quoted)", render: r => <code className="num whitespace-pre">{String(r.before)}</code> },
            { key: "after", label: "After (quoted)", render: r => <code className="num whitespace-pre">{String(r.after)}</code> }
          ]}
          rows={(choice.examples ?? []) as unknown as Array<Record<string, unknown>>} />
        <p className="text-xs leading-5 text-muted">
          Up to five examples are shown. Approving rechecks the whole dataset and applies this one rule to all {fmtInt(choice.candidate_cells)} eligible cells.
        </p>
        <label htmlFor={id} className="flex cursor-pointer items-start gap-3 text-sm">
          <input id={id} type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} className="mt-1 size-4 accent-[hsl(var(--brand))]" />
          I reviewed these examples and authorize this specific correction.
        </label>
        <Button variant="primary" disabled={!confirmed || disabled || busy} onClick={() => {
          const form = new FormData();
          form.set("run_id", runId); form.set("rule_fingerprint", choice.fingerprint);
          form.set("review_token", token); form.set("confirm", "yes");
          onApply(form);
        }}>{busy ? "Applying…" : "Apply correction"}</Button>
      </PanelBody>
    </Panel>
  );
}

export function ReviewPanel({ runId }: { runId: string }) {
  const qc = useQueryClient();
  const review = useQuery({ queryKey: ["review", runId], queryFn: api.review, retry: false });
  const apply = useMutation({
    mutationFn: api.applyReview,
    onSuccess: async ({ run }) => {
      qc.setQueryData<CleanResult | null>(["cleanResult"], prev => (prev ? { ...prev, cleaning_ui: run } : prev));
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["review"] }),
        qc.invalidateQueries({ queryKey: ["overview"] })
      ]);
      toast.success("Correction applied and validated. The active dataset now points to the new version.");
    }
  });

  const rollback = useMutation({
    mutationFn: api.rollbackReview,
    onSuccess: async ({ run }) => {
      qc.setQueryData<CleanResult | null>(["cleanResult"], prev => (prev ? { ...prev, cleaning_ui: run } : prev));
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["review"] }),
        qc.invalidateQueries({ queryKey: ["overview"] })
      ]);
      toast.success("Reviewed corrections rolled back. The original validated export is active again.");
    }
  });

  if (review.isLoading) return <Skeleton className="h-48" />;
  if (review.isError) return <Alert tone="warn" title="Review is unavailable">{(review.error as Error).message}</Alert>;
  const r = review.data!;

  return (
    <div className="space-y-5">
      <Alert tone="info" title="Approval is scoped to this browser session">
        This is not an authenticated approver. Every approval writes a new validated file and an append-only audit event; earlier outputs are never overwritten.
      </Alert>
      <div className="grid gap-3 sm:grid-cols-3">
        <Stat label="Rules approved" value={fmtInt(r.approved_steps)} />
        <Stat label="Cells edited" value={fmtInt(r.approved_cells)} />
        <Stat label="Rules available now" value={fmtInt(r.choices.length)} />
      </div>
      {apply.isError && <Alert tone="bad" title="Approval was blocked">{(apply.error as Error).message}</Alert>}
      {rollback.isError && <Alert tone="bad" title="Rollback was blocked">{(rollback.error as Error).message}</Alert>}
      {r.rolled_back && (
        <Alert tone="info" title="This review is closed">
          The original validated export was restored. Earlier automatic conversions remain. Run cleaning again to request new corrections.
        </Alert>
      )}
      {r.can_rollback && !r.rolled_back && (
        <Panel>
          <PanelHeader title="Undo the approved corrections"
            description="Restores the original validated export. Automatic numeric conversions stay, and the audit history is kept."
            actions={
              <Button size="sm" variant="danger" disabled={rollback.isPending} onClick={() => {
                const form = new FormData();
                form.set("run_id", r.run_id);
                form.set("review_token", r.token);
                form.set("confirm", "yes");
                rollback.mutate(form);
              }}>
                <Undo2 className="size-3.5" /> {rollback.isPending ? "Rolling back…" : "Roll back corrections"}
              </Button>} />
        </Panel>
      )}
      {r.expired ? (
        <Alert tone="warn" title="The approval window for this run has closed">
          New corrections can no longer be approved here — run the cleaner again to get a fresh review.
          {r.can_rollback && " Corrections you already approved can still be undone below."}
        </Alert>
      ) : r.choices.length === 0 ? (
        <Alert tone="ok" title="Nothing left to approve">There are no eligible corrections for this run. Any corrections the engine found but declined to offer are listed under Findings.</Alert>
      ) : r.choices.map(c => (
        <Choice key={c.fingerprint} choice={c} runId={r.run_id} token={r.token} disabled={apply.isPending}
          busy={apply.isPending && apply.variables?.get("rule_fingerprint") === c.fingerprint}
          onApply={form => apply.mutate(form)} />
      ))}
      <Panel>
        <PanelHeader title="Approval history" description={`Policy ${r.policy_version} · run ${r.run_id.slice(0, 8)}`} />
        <PanelBody>
          <DataTable empty="No approvals have been recorded for this run."
            columns={[
              { key: "at", label: "When", render: x => fmtWhen(String(x.at)) },
              { key: "actor", label: "Actor" },
              { key: "changed_cells", label: "Cells changed", numeric: true },
              { key: "fingerprint", label: "Rule fingerprint", render: x => <code className="num">{String(x.fingerprint)}</code> }
            ]}
            rows={r.events as unknown as Array<Record<string, unknown>>} />
        </PanelBody>
      </Panel>
    </div>
  );
}
