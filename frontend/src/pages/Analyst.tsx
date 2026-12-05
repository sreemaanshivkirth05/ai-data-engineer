import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { CornerDownLeft, RotateCcw } from "lucide-react";
import { toast } from "sonner";
import { api, ApiError } from "@/lib/api";
import type { AnalysisTurn } from "@/lib/types";
import { Alert, Button, DataTable, PageHeader, Panel, PanelBody } from "@/components/ui/primitives";
import { AnswerChart } from "@/components/analyst/AnswerChart";
import { fmtInt } from "@/lib/format";

/**
 * Ask questions about the active dataset, in plain English, one after another.
 *
 * Each answer is computed from the file — the figures in the sentence are the
 * figures that came out of the calculation. A chart appears only where the
 * result has a shape worth looking at, and a question that cannot be answered
 * is refused with the reason rather than answered with something else.
 */

const OPENERS = [
  "How many rows are there?",
  "What is the average order_total by region?",
  "How has it changed over time?",
];

function Turn({ turn }: { turn: AnalysisTurn }) {
  const table = turn.table ?? [];
  const showTable = table.length > 1 && !turn.chart;

  return (
    <article className="border-t border-line py-6 first:border-t-0 first:pt-0">
      <h3 className="text-[15px] font-semibold tracking-[-0.01em]">{turn.question}</h3>

      {turn.value !== null && turn.value_label && (
        <p className="mt-3 flex items-baseline gap-2">
          <span className="text-[30px] font-semibold tracking-[-0.03em] tabular-nums">
            {turn.value.toLocaleString(undefined, {
              maximumFractionDigits: Number.isInteger(turn.value) ? 0 : 2,
            })}
          </span>
          <span className="text-[13px] text-muted">{turn.value_label}</span>
        </p>
      )}

      <p className="mt-2 max-w-[74ch] text-[14.5px] leading-relaxed">{turn.answer}</p>

      {turn.caveats?.length > 0 && (
        <ul className="mt-2.5 max-w-[74ch] list-disc space-y-1 pl-5 text-[13px] text-muted">
          {turn.caveats.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}

      {turn.chart && <AnswerChart chart={turn.chart} />}

      {showTable && (
        <div className="mt-4">
          <DataTable
            columns={[
              { key: "key", label: turn.spec.group_by ?? "Group" },
              { key: "value", label: turn.value_label ?? "Value", numeric: true },
            ]}
            rows={table.map((row) => ({
              key: row.key,
              value: row.value === null ? "—" : row.value.toLocaleString(),
            }))}
            maxHeight="280px"
          />
        </div>
      )}

      {/* How the question was read. A literal reading is weaker than a model's,
          and someone comparing two answers deserves to know which they got. */}
      <p className="mt-3 text-[12px] text-muted">
        {turn.planned_by === "model"
          ? "Read by the configured model, then checked against the real columns."
          : turn.planned_by === "previous"
            ? "Carried over from your previous question."
            : "Read literally from your wording — no model is configured, so this is a plain reading."}
        {" "}
        {fmtInt(turn.rows_considered)} rows used.
      </p>
    </article>
  );
}

export default function Analyst() {
  const queryClient = useQueryClient();
  const [question, setQuestion] = useState("");
  const [refusal, setRefusal] = useState("");
  const endRef = useRef<HTMLDivElement>(null);

  const thread = useQuery({ queryKey: ["analysis"], queryFn: ({ signal }) => api.analysisThread(signal) });
  const turns = thread.data?.turns ?? [];

  const asking = useMutation({
    mutationFn: (text: string) => api.ask(text),
    onSuccess: (result) => {
      queryClient.setQueryData(["analysis"], (current: typeof thread.data) =>
        current ? { ...current, turns: result.turns } : current);
      setQuestion("");
      setRefusal("");
    },
    onError: (error: ApiError) => {
      // A refusal is information, not a failure: it says what the engine could
      // not do and why, which is more useful than a toast that disappears.
      if (error.status === 422 || error.status === 400) setRefusal(error.message);
      else toast.error(error.message);
    },
  });

  const resetting = useMutation({
    mutationFn: () => api.resetThread(),
    onSuccess: () => {
      queryClient.setQueryData(["analysis"], (current: typeof thread.data) =>
        current ? { ...current, turns: [] } : current);
      setRefusal("");
    },
  });

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length]);

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const text = question.trim();
    if (text) asking.mutate(text);
  };

  const dataset = thread.data?.dataset;

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Ask about your data"
        description="Plain English questions, answered from the file itself. Each answer builds on the one before it."
        actions={
          turns.length > 0 ? (
            <Button variant="ghost" onClick={() => resetting.mutate()} disabled={resetting.isPending}>
              <RotateCcw className="mr-1.5 h-4 w-4" />
              Start over
            </Button>
          ) : undefined
        }
      />

      {!dataset && !thread.isLoading && (
        <Alert tone="info" title="No dataset is active">
          <p>
            Analysis works on the file you currently have active. Upload one on the{" "}
            <Link to="/cleaner" className="underline underline-offset-2">
              cleaner
            </Link>{" "}
            or the{" "}
            <Link to="/datasets" className="underline underline-offset-2">
              datasets
            </Link>{" "}
            page first.
          </p>
        </Alert>
      )}

      {dataset && (
        <Panel>
          <PanelBody>
            {turns.length === 0 ? (
              <div className="py-2">
                <p className="text-[14.5px]">
                  Ask anything about <code className="font-medium">{dataset.name}</code>.
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  {OPENERS.map((opener) => (
                    <button
                      key={opener}
                      type="button"
                      onClick={() => setQuestion(opener)}
                      className="rounded-full border border-line px-3 py-1.5 text-[12.5px] text-muted hover:border-brand hover:text-fg"
                    >
                      {opener}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div className="flex flex-col">
                {turns.map((turn, index) => (
                  <Turn key={`${turn.question}-${index}`} turn={turn} />
                ))}
                <div ref={endRef} />
              </div>
            )}
          </PanelBody>
        </Panel>
      )}

      {refusal && (
        <Alert tone="warn" title="That question was not answered">
          {refusal}
        </Alert>
      )}

      {turns.length > 0 && turns[turns.length - 1].follow_ups?.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {turns[turns.length - 1].follow_ups.map((suggestion) => (
            <button
              key={suggestion}
              type="button"
              disabled={asking.isPending}
              onClick={() => asking.mutate(suggestion)}
              className="rounded-full border border-line px-3 py-1.5 text-[12.5px] text-muted hover:border-brand hover:text-fg disabled:opacity-50"
            >
              {suggestion}
            </button>
          ))}
        </div>
      )}

      {dataset && (
        <form onSubmit={submit} className="sticky bottom-4 flex items-center gap-3 rounded-xl border border-line bg-surface/95 p-2.5 shadow-lg backdrop-blur">
          <input
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            disabled={asking.isPending}
            placeholder={turns.length ? "Ask a follow-up…" : "Ask a question about this file…"}
            aria-label="Your question"
            className="min-w-0 flex-1 bg-transparent px-2.5 py-2 text-[14.5px] outline-none placeholder:text-muted"
          />
          <Button variant="primary" type="submit" disabled={asking.isPending || !question.trim()}>
            {asking.isPending ? "Working…" : <><CornerDownLeft className="mr-1.5 h-4 w-4" />Ask</>}
          </Button>
        </form>
      )}
    </div>
  );
}
