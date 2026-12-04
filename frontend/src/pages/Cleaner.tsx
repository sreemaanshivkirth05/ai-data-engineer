import { useMemo, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Download, Undo2 } from "lucide-react";
import { toast } from "sonner";
import { api, ApiError } from "@/lib/api";
import type { AnswerMap, ApprovalResult, CleaningPlan, Decision, PlanResponse } from "@/lib/types";
import {
  Alert, Button, PageHeader, Panel, PanelBody, PanelHeader, Textarea,
} from "@/components/ui/primitives";
import { Dropzone } from "@/components/ui/Dropzone";
import { DecisionList } from "@/components/cleaner/DecisionList";
import { fmtInt } from "@/lib/format";

/**
 * Cleaning, in three steps: the file, what you want, what it will do.
 *
 * The contract fields that used to live on this form — decimal precision,
 * allowed categories, date formats — are now asked for on the decision they
 * belong to, once you can see the column and the count. Nothing is demanded
 * before the file has been read.
 */

/**
 * Restate where things stand after applying.
 *
 * The server writes the summary for the plan it just built, which is correct
 * until something is applied. From then on the page knows more than that
 * sentence does, so it writes its own in the same shape.
 */
function summarize(decisions: Decision[]): string {
  const count = (state: Decision["state"]) =>
    decisions.filter((item) => item.state === state).length;

  const parts: string[] = [];
  const done = count("done");
  if (done) parts.push(`${done} applied`);
  const ready = count("ready");
  if (ready) parts.push(`${ready} still ready to apply`);
  const blocked = count("blocked");
  if (blocked) parts.push(`${blocked} waiting on an answer from you`);
  const unsupported = count("unsupported");
  if (unsupported) parts.push(`${unsupported} this tool cannot do`);
  const offered = count("offered");
  if (offered) parts.push(`${offered} found but not selected`);

  if (!parts.length) return "Nothing left to do on this file.";
  const sentence =
    parts.length === 1 ? parts[0] : `${parts.slice(0, -1).join(", ")}, and ${parts.at(-1)}`;
  return sentence.charAt(0).toUpperCase() + sentence.slice(1) + ".";
}

const EXAMPLES = [
  "Trim the extra spaces",
  "Remove duplicate rows, leave the IDs alone",
  "Fix the dates and the blank values",
  "Clean it up, but don't touch the emails",
];

function RequestStep({
  busy, onSubmit,
}: {
  busy: boolean;
  onSubmit: (file: File, request: string) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [request, setRequest] = useState("");
  const [error, setError] = useState("");

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (!file) {
      setError("Choose a file first.");
      return;
    }
    setError("");
    onSubmit(file, request.trim());
  };

  return (
    <form onSubmit={submit} className="flex flex-col gap-5">
      <div>
        <h2 className="text-[15px] font-semibold tracking-[-0.01em]">Your file</h2>
        <p className="mt-1 text-[13px] text-muted">
          CSV, Excel, JSON or Parquet. The original is never overwritten.
        </p>
        <div className="mt-3">
          <Dropzone file={file} onFile={setFile} disabled={busy} />
        </div>
      </div>

      <div>
        <label htmlFor="request" className="text-[15px] font-semibold tracking-[-0.01em]">
          What would you like done?
        </label>
        <p className="mt-1 text-[13px] text-muted">
          In your own words. Leave it blank and the file will just be described to you.
        </p>
        <Textarea
          id="request"
          rows={3}
          value={request}
          onChange={(event) => setRequest(event.target.value)}
          disabled={busy}
          placeholder="Trim the extra spaces and remove duplicate rows, but leave the IDs alone"
          className="mt-3"
        />
        <div className="mt-2.5 flex flex-wrap gap-2">
          {EXAMPLES.map((example) => (
            <button
              key={example}
              type="button"
              disabled={busy}
              onClick={() => setRequest(example)}
              className="rounded-full border border-line px-3 py-1.5 text-[12.5px] text-muted hover:border-brand hover:text-fg disabled:opacity-50"
            >
              {example}
            </button>
          ))}
        </div>
      </div>

      {error && <Alert tone="warn">{error}</Alert>}

      <div>
        <Button type="submit" variant="primary" disabled={busy}>
          {busy ? "Reading your file…" : "See what it would do"}
        </Button>
      </div>
    </form>
  );
}

function Outcome({
  result, onUndo, undoing,
}: {
  result: ApprovalResult;
  onUndo: () => void;
  undoing: boolean;
}) {
  const cells = result.applied.reduce((total, item) => total + (item.cells ?? 0), 0);
  const tone = result.failed.length ? "warn" : "ok";

  return (
    <Alert tone={tone} title={result.failed.length ? "Partly applied" : "Applied"}>
      <p>{result.message}</p>
      {result.failed.length > 0 && (
        <p className="mt-2">
          Nothing after the failure was attempted, so the file is in a state you can
          still reason about. Read the plan again to carry on from there.
        </p>
      )}
      {result.refused.length > 0 && (
        <ul className="mt-2 list-disc pl-5">
          {result.refused.map((item) => (
            <li key={item.id}>
              {item.column ? <code>{item.column}</code> : item.id}: {item.reason}
            </li>
          ))}
        </ul>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-3">
        {result.applied.length > 0 && (
          <Button variant="secondary" onClick={onUndo} disabled={undoing}>
            <Undo2 className="mr-1.5 h-4 w-4" />
            {undoing ? "Putting it back…" : `Undo ${fmtInt(cells)} changes`}
          </Button>
        )}
        <a
          href="/download-cleaned-dataset"
          className="inline-flex items-center gap-1.5 text-[13.5px] underline decoration-line underline-offset-2 hover:decoration-brand"
        >
          <Download className="h-4 w-4" />
          Download the result
        </a>
      </div>
    </Alert>
  );
}

export default function Cleaner() {
  const queryClient = useQueryClient();
  const [plan, setPlan] = useState<CleaningPlan | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [request, setRequest] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [answers, setAnswers] = useState<AnswerMap>({});
  const [outcome, setOutcome] = useState<ApprovalResult | null>(null);

  const adopt = (response: PlanResponse) => {
    setPlan(response.plan);
    setSelected(new Set(response.plan.decisions.filter((d) => d.selected).map((d) => d.id)));
    setOutcome(null);
    queryClient.invalidateQueries({ queryKey: ["overview"] });
  };

  const planning = useMutation({
    mutationFn: ({ chosen, text, given }: { chosen: File; text: string; given: AnswerMap }) => {
      const form = new FormData();
      form.set("dataset", chosen);
      form.set("request_text", text);
      form.set("answers", JSON.stringify(given));
      return api.plan(form);
    },
    onSuccess: adopt,
    onError: (error: ApiError) => toast.error(error.message),
  });

  const approving = useMutation({
    mutationFn: (ids: string[]) => api.approvePlan(ids),
    onSuccess: (result) => {
      setOutcome(result);
      if (result.applied.length) toast.success(result.message);
      else toast.error(result.message);

      // Deliberately not re-planning from the file here. Re-uploading it would
      // start a fresh run against the untouched original, which loses the undo
      // and offers the work that was just done all over again. The applied
      // rows are marked instead, and stay on screen so the run reads as a
      // history of what happened.
      const applied = new Set(result.applied.map((item) => item.id));
      setPlan((current) => {
        if (!current) return current;
        const decisions = current.decisions.map((decision) =>
          applied.has(decision.id)
            ? {
                ...decision,
                state: "done" as const,
                selected: false,
                selectable: false,
                fingerprint: null,
                reason: "Applied in this run. Undo puts it back.",
              }
            : decision,
        );
        // The summary came from the server describing the plan before any of
        // this ran. Leaving it would keep saying "ready to apply" about
        // changes that have already been applied.
        return { ...current, decisions, summary: summarize(decisions) };
      });
      setSelected(new Set());
      queryClient.invalidateQueries({ queryKey: ["overview"] });
    },
    onError: (error: ApiError) => toast.error(error.message),
  });

  const undoing = useMutation({
    mutationFn: () => api.undoPlan(),
    onSuccess: (result) => {
      toast.success(result.message);
      setOutcome(null);
      if (file) planning.mutate({ chosen: file, text: request, given: answers });
      queryClient.invalidateQueries({ queryKey: ["overview"] });
    },
    onError: (error: ApiError) => toast.error(error.message),
  });

  const start = (chosen: File, text: string) => {
    setFile(chosen);
    setRequest(text);
    setAnswers({});
    planning.mutate({ chosen, text, given: {} });
  };

  const toggle = (id: string, next: boolean) =>
    setSelected((current) => {
      const updated = new Set(current);
      if (next) updated.add(id);
      else updated.delete(id);
      return updated;
    });

  const answer = (id: string, next: Record<string, unknown>) =>
    setAnswers((current) => ({ ...current, [id]: next }));

  const replan = () => {
    if (file) planning.mutate({ chosen: file, text: request, given: answers });
  };

  const tickedCount = useMemo(() => {
    if (!plan) return 0;
    return plan.decisions.filter((item) => selected.has(item.id) && item.fingerprint).length;
  }, [plan, selected]);

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Clean a dataset"
        description="Say what you want in plain English. Nothing changes until you approve it, and anything applied can be undone."
      />

      <Panel>
        <PanelHeader title="Start here" />
        <PanelBody>
          <RequestStep busy={planning.isPending} onSubmit={start} />
        </PanelBody>
      </Panel>

      {outcome && (
        <Outcome result={outcome} onUndo={() => undoing.mutate()} undoing={undoing.isPending} />
      )}

      {plan && (
        <Panel>
          <PanelHeader
            title="What it would do"
            description={plan.summary}
          />
          <PanelBody className="flex flex-col gap-6">
            {/* A request that could not be carried out is said out loud. Being
                quiet about it would let someone assume it happened. */}
            {plan.unmatched.length > 0 && (
              <Alert tone="warn" title="Part of your request was not acted on">
                <p>This tool cleans a single file. It did not do:</p>
                <ul className="mt-1.5 list-disc pl-5">
                  {plan.unmatched.map((phrase) => (
                    <li key={phrase}>“{phrase}”</li>
                  ))}
                </ul>
              </Alert>
            )}

            {plan.deferred_answers.length > 0 && (
              <Alert tone="info" title="Some answers are kept for the next run">
                <ul className="list-disc pl-5">
                  {plan.deferred_answers.map((item) => (
                    <li key={item.id}>
                      <code>{item.column}</code>: {item.reason}
                    </li>
                  ))}
                </ul>
              </Alert>
            )}

            {plan.decisions.length === 0 ? (
              <p className="text-[14px] text-muted">
                Nothing in this file needs attention.
              </p>
            ) : (
              <DecisionList
                decisions={plan.decisions}
                selected={selected}
                answers={answers}
                onToggle={toggle}
                onAnswer={answer}
                onReplan={replan}
                replanning={planning.isPending}
              />
            )}

            {plan.withheld.length > 0 && (
              <Alert tone="info" title="Held back by the engine">
                <ul className="list-disc pl-5">
                  {plan.withheld.map((item, index) => (
                    <li key={index}>
                      {item.column ? <code>{item.column}</code> : "dataset"}: {item.reason}
                      {item.candidates ? ` (${fmtInt(item.candidates)} values)` : ""}
                    </li>
                  ))}
                </ul>
              </Alert>
            )}
          </PanelBody>
        </Panel>
      )}

      {plan && tickedCount > 0 && (
        <div className="sticky bottom-4 z-10 flex flex-wrap items-center gap-4 rounded-xl border border-brand/40 bg-surface/95 px-4 py-3.5 shadow-lg backdrop-blur">
          <p className="flex-1 text-[13.5px]">
            {tickedCount === 1 ? "1 change" : `${tickedCount} changes`} ticked. Nothing has been
            applied yet.
          </p>
          <Button variant="primary" onClick={() => approving.mutate([...selected])} disabled={approving.isPending}>
            {approving.isPending ? "Applying…" : `Apply ${tickedCount === 1 ? "this change" : "these changes"}`}
          </Button>
        </div>
      )}
    </div>
  );
}
