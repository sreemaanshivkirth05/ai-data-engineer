import { CheckCircle2, CircleDashed, ShieldAlert, XCircle, type LucideIcon } from "lucide-react";
import type { CleaningRunStatus } from "@/lib/types";
import { fmtInt } from "@/lib/format";
import { cn } from "@/lib/utils";

type Lane = {
  name: string; question: string; verdict: string; detail: string;
  tone: "ok" | "warn" | "bad" | "idle"; icon: LucideIcon;
};

const toneText = { ok: "text-ok", warn: "text-warn", bad: "text-bad", idle: "text-muted" } as const;
const toneBar = { ok: "bg-ok", warn: "bg-warn", bad: "bg-bad", idle: "bg-line" } as const;

/**
 * The three-lane ledger mirrors the backend contract: integrity, execution and
 * business quality are separate claims and are never merged into one score.
 */
export function lanesFor(run: CleaningRunStatus): Lane[] {
  const failed = run.failed_steps > 0 || !run.validation_passed;
  const converted = run.converted_cells ?? 0;
  const approved = run.approved_cells ?? 0;
  return [
    {
      name: "Integrity", question: "Did the output match the source?",
      verdict: run.validation_passed ? "Passed" : "Failed",
      detail: run.validation_passed
        ? "Row count, schema, protected fields and disk round-trip all matched."
        : "A validation gate failed. Do not use this output.",
      tone: run.validation_passed ? "ok" : "bad", icon: run.validation_passed ? CheckCircle2 : XCircle
    },
    {
      name: "Execution", question: "What actually changed?",
      verdict: failed ? "Failed" : run.changes_applied ? `${fmtInt(run.applied_steps)} applied` : "No changes",
      detail: failed ? `${fmtInt(run.failed_steps)} step(s) failed.` : run.changes_applied
        ? `${fmtInt(converted)} cell(s) converted${approved ? `, ${fmtInt(approved)} trimmed after approval` : ""}. ${fmtInt(run.review_required_steps)} suggestion(s) still held for review.`
        : `No values were modified. ${fmtInt(run.review_required_steps)} suggestion(s) are held for review.`,
      tone: failed ? "bad" : run.review_required_steps > 0 ? "warn" : "ok", icon: failed ? XCircle : run.review_required_steps > 0 ? ShieldAlert : CheckCircle2
    },
    {
      name: "Business quality", question: "Is the data fit for its purpose?",
      verdict: "Not assessed",
      detail: "No validated business contract exists, so no quality rating is claimed.",
      tone: "idle", icon: CircleDashed
    }
  ];
}

export function TrustLedger({ run, compact = false }: { run: CleaningRunStatus; compact?: boolean }) {
  const lanes = lanesFor(run);
  return (
    <div className="overflow-hidden rounded-lg border border-line bg-surface">
      <div className="border-b border-line px-5 py-4">
        <p className="text-sm font-medium">{run.headline}</p>
        {!compact && <p className="mt-1 text-xs leading-5 text-muted">{run.description}</p>}
      </div>
      <ol className="grid divide-y divide-line sm:grid-cols-3 sm:divide-x sm:divide-y-0">
        {lanes.map(l => (
          <li key={l.name} className="relative px-5 pb-4 pt-5">
            <span className={cn("absolute inset-x-0 top-0 h-0.5", toneBar[l.tone])} aria-hidden="true" />
            <div className="flex items-center gap-2">
              <l.icon className={cn("size-4", toneText[l.tone])} aria-hidden="true" />
              <span className="text-xs font-medium">{l.name}</span>
            </div>
            <p className={cn("mt-2 text-lg font-medium", toneText[l.tone])}>{l.verdict}</p>
            {!compact && <p className="mt-1 text-2xs text-muted">{l.question}</p>}
            <p className="mt-2 text-xs leading-5 text-muted">{l.detail}</p>
          </li>
        ))}
      </ol>
    </div>
  );
}
