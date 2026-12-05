import { lazy, Suspense, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw, Send } from "lucide-react";
import { toast } from "sonner";
import { api, ApiError } from "@/lib/api";
import type { DesignProposal, DesignQuestion, DesignState } from "@/lib/types";
import {
  Alert, Badge, Button, PageHeader, Panel, PanelBody, PanelHeader, Textarea,
} from "@/components/ui/primitives";

const Mermaid = lazy(() => import("@/components/charts/Mermaid"));

/**
 * Work out an architecture by talking about it.
 *
 * It asks only the questions whose answers change the design, and says why
 * each one matters. The costs are arithmetic over a dated table of list
 * prices, and every line shows what it assumed — an estimate you cannot argue
 * with is not worth having.
 */

const EXAMPLE =
  "We're a 30-person e-commerce company. Our orders are in Shopify, payments in " +
  "Stripe, and we have a Postgres database. The leadership team wants dashboards.";

function Questions({
  questions, onAnswer, busy,
}: {
  questions: DesignQuestion[];
  onAnswer: (key: string, value: string) => void;
  busy: boolean;
}) {
  if (!questions.length) return null;
  return (
    <div className="flex flex-col gap-5">
      {questions.map((item) => (
        <div key={item.key}>
          <h3 className="text-[15px] font-semibold tracking-[-0.01em]">{item.question}</h3>
          <p className="mt-1 max-w-[70ch] text-[13px] text-muted">{item.why}</p>
          <div className="mt-2.5 flex flex-wrap gap-2">
            {item.options.map((option) => (
              <button
                key={option}
                type="button"
                disabled={busy}
                onClick={() => onAnswer(item.key, option)}
                className="rounded-full border border-line px-3 py-1.5 text-[12.5px] hover:border-brand hover:text-fg disabled:opacity-50"
              >
                {option}
              </button>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

function Costs({ cost }: { cost: DesignProposal["cost"] }) {
  return (
    <section>
      <h3 className="text-[15px] font-semibold tracking-[-0.01em]">What it would cost</h3>

      <table className="mt-3 w-full text-[13.5px]">
        <thead>
          <tr className="border-b border-line text-left text-muted">
            <th scope="col" className="py-2 font-medium">Item</th>
            <th scope="col" className="py-2 text-right font-medium">Per month</th>
          </tr>
        </thead>
        <tbody>
          {cost.lines.map((line) => (
            <tr key={line.item} className="border-b border-line align-top">
              <td className="py-2.5 pr-4">
                <span>{line.item}</span>
                {/* The basis is the whole value of the line. Hiding it would
                    leave a number nobody can check. */}
                <span className="mt-0.5 block text-[12px] text-muted">{line.basis}</span>
              </td>
              <td className="py-2.5 text-right tabular-nums">
                {line.monthly === 0 ? "free" : `$${line.monthly.toLocaleString(undefined, {
                  minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}
              </td>
            </tr>
          ))}
          <tr className="font-semibold">
            <td className="py-3">Total</td>
            <td className="py-3 text-right tabular-nums">
              ${cost.total_month.toLocaleString(undefined, { maximumFractionDigits: 0 })}
              <span className="ml-2 text-[12.5px] font-normal text-muted">
                ≈ ${cost.yearly.toLocaleString(undefined, { maximumFractionDigits: 0 })}/yr
              </span>
            </td>
          </tr>
        </tbody>
      </table>

      {cost.verdict && <p className="mt-3 text-[14px]">{cost.verdict}</p>}

      <ul className="mt-3 list-disc space-y-1 pl-5 text-[12.5px] text-muted">
        {cost.assumptions.map((note) => (
          <li key={note}>{note}</li>
        ))}
        <li>{cost.note}</li>
      </ul>
    </section>
  );
}

function Proposal({ proposal }: { proposal: DesignProposal }) {
  return (
    <div className="flex flex-col gap-8">
      <section>
        <div className="flex flex-wrap items-center gap-3">
          <h3 className="text-[17px] font-semibold tracking-[-0.02em]">{proposal.shape_name}</h3>
          <Badge tone="brand">{proposal.shape}</Badge>
        </div>
        <p className="mt-1.5 max-w-[72ch] text-[14.5px]">{proposal.idea}</p>
        <p className="mt-1 max-w-[72ch] text-[13px] text-muted">{proposal.fits}</p>
        {proposal.because.length > 0 && (
          <p className="mt-2 max-w-[72ch] text-[13.5px]">
            <span className="text-muted">Chosen because </span>
            {proposal.because.join("; ")}.
          </p>
        )}
      </section>

      <section>
        <h3 className="text-[15px] font-semibold tracking-[-0.01em]">The shape of it</h3>
        <div className="mt-3 overflow-x-auto rounded-lg border border-line bg-raised p-3">
          <Suspense fallback={<div className="h-[180px] animate-pulse rounded bg-surface" />}>
            <Mermaid source={proposal.diagram} />
          </Suspense>
        </div>
      </section>

      <section>
        <h3 className="text-[15px] font-semibold tracking-[-0.01em]">The pieces</h3>
        <ul className="mt-3 overflow-hidden rounded-xl border border-line">
          {proposal.components.map((item) => (
            <li key={item.step} className="border-b border-line p-4 last:border-b-0">
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="text-[12px] uppercase tracking-wide text-muted">{item.step}</span>
                <span className="text-[14.5px] font-semibold">{item.tool}</span>
              </div>
              <p className="mt-1.5 max-w-[72ch] text-[13.5px]">{item.does}</p>
              <p className="mt-1 max-w-[72ch] text-[13px] text-muted">{item.why}</p>
              {item.alternatives.length > 0 && (
                <p className="mt-1.5 text-[12.5px] text-muted">
                  Instead: {item.alternatives.join(" · ")}
                </p>
              )}
            </li>
          ))}
        </ul>
      </section>

      <Costs cost={proposal.cost} />
    </div>
  );
}

export default function Architect() {
  const queryClient = useQueryClient();
  const [text, setText] = useState("");

  const design = useQuery({ queryKey: ["design"], queryFn: ({ signal }) => api.designState(signal) });
  const put = (next: DesignState) => queryClient.setQueryData(["design"], next);

  const describing = useMutation({
    mutationFn: (said: string) => api.describeDesign(said),
    onSuccess: (next) => { put(next); setText(""); },
    onError: (error: ApiError) => toast.error(error.message),
  });
  const answering = useMutation({
    mutationFn: ({ key, value }: { key: string; value: string }) => api.answerDesign(key, value),
    onSuccess: put,
    onError: (error: ApiError) => toast.error(error.message),
  });
  const resetting = useMutation({
    mutationFn: () => api.resetDesign(),
    onSuccess: put,
  });

  const state = design.data;
  const busy = describing.isPending || answering.isPending;
  const started = (state?.turns?.length ?? 0) > 0;

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Design a pipeline"
        description="Describe what you are trying to build. It asks what it needs to know, then proposes something with the tools named and the monthly bill worked out."
        actions={
          started ? (
            <Button variant="ghost" onClick={() => resetting.mutate()} disabled={resetting.isPending}>
              <RotateCcw className="mr-1.5 h-4 w-4" />
              Start over
            </Button>
          ) : undefined
        }
      />

      <Panel>
        <PanelHeader
          title={started ? "Tell it more" : "What are you building?"}
          description={
            started
              ? "Push back, change an answer, or add anything it has not asked about."
              : "A sentence or two is enough to begin."
          }
        />
        <PanelBody>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              if (text.trim()) describing.mutate(text.trim());
            }}
            className="flex flex-col gap-3"
          >
            <Textarea
              rows={3}
              value={text}
              onChange={(event) => setText(event.target.value)}
              disabled={busy}
              placeholder={EXAMPLE}
              aria-label="Describe what you are building"
            />
            <div className="flex flex-wrap items-center gap-3">
              <Button variant="primary" type="submit" disabled={busy || !text.trim()}>
                <Send className="mr-1.5 h-4 w-4" />
                {busy ? "Thinking…" : started ? "Add this" : "Start"}
              </Button>
              {!started && (
                <button
                  type="button"
                  onClick={() => setText(EXAMPLE)}
                  className="text-[13px] text-muted underline decoration-line underline-offset-2 hover:text-fg"
                >
                  Use the example
                </button>
              )}
            </div>
          </form>
        </PanelBody>
      </Panel>

      {state && state.questions.length > 0 && (
        <Panel>
          <PanelHeader
            title="A few things worth knowing"
            description={`${state.readiness.answered} of ${state.readiness.total} answered. Each of these changes the design — nothing here is a form field.`}
          />
          <PanelBody>
            <Questions
              questions={state.questions}
              busy={busy}
              onAnswer={(key, value) => answering.mutate({ key, value })}
            />
          </PanelBody>
        </Panel>
      )}

      {state?.proposal ? (
        <Panel>
          <PanelHeader
            title="What I'd build"
            description="Answer more above and this changes accordingly."
          />
          <PanelBody>
            <Proposal proposal={state.proposal} />
          </PanelBody>
        </Panel>
      ) : (
        started && (
          <Alert tone="info" title="Not enough to go on yet">
            Answer a couple of the questions above and a proposal will appear here.
          </Alert>
        )
      )}
    </div>
  );
}
