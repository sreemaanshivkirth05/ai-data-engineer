import { useState } from "react";
import type { AnswerForm, AnswerMap, Decision, DecisionState } from "../../lib/types";
import { Button, Input } from "../ui/primitives";

/**
 * The decision ledger.
 *
 * Every row answers three questions in the same order, every time: what was
 * found, what would be done about it, and why that is the proposal. A row
 * that cannot answer all three has no business being on the screen.
 *
 * The left rail carries the state as colour and words together, never colour
 * alone — "protected" and "needs you" have to survive a greyscale print and a
 * colour-blind reader.
 */

const GROUPS: { state: DecisionState; title: string; blurb: string }[] = [
  {
    state: "unsupported",
    title: "You asked for this, but it cannot be done here",
    blurb: "This tool has no verified way to carry these out, so it will not pretend to. Nothing about them has changed.",
  },
  {
    state: "blocked",
    title: "Needs an answer from you",
    blurb: "The engine will not guess these. Answer the question and it can build a rule it is able to check.",
  },
  {
    state: "done",
    title: "Applied in this run",
    blurb: "Already written to the working copy. Undo puts the file back as it was.",
  },
  {
    state: "ready",
    title: "Ready to apply",
    blurb: "You asked for these. Untick anything you would rather keep as it is.",
  },
  {
    state: "offered",
    title: "Also found",
    blurb: "Not what you asked for, so not selected. Tick any you want included.",
  },
  {
    state: "protected",
    title: "Will not be changed",
    blurb: "Kept exactly as they arrived, whatever is requested.",
  },
  {
    state: "excluded",
    title: "Left alone, as you asked",
    blurb: "",
  },
];

const RAIL: Record<DecisionState, string> = {
  unsupported: "bg-bad",
  done: "bg-ok",
  blocked: "bg-warn",
  ready: "bg-brand",
  offered: "bg-line",
  protected: "bg-muted",
  excluded: "bg-line",
};

function Rail({ state }: { state: DecisionState }) {
  return <span aria-hidden className={`mt-1 h-full w-[3px] shrink-0 rounded-full ${RAIL[state]}`} />;
}

/** The inline question. This is what used to be a field on the upload form. */
function AnswerFields({
  decisionId, form, value, onChange,
}: {
  decisionId: string;
  form: AnswerForm;
  value: Record<string, unknown> | undefined;
  onChange: (next: Record<string, unknown>) => void;
}) {
  if (form.options?.length) {
    const name = `${decisionId}-choice`;
    return (
      <fieldset className="mt-3 rounded-lg border border-line bg-raised p-3">
        <legend className="px-1 text-[13px] font-medium">{form.question}</legend>
        <div className="mt-1 flex flex-col gap-2">
          {form.options.map((option) => (
            <label key={option.value} className="flex items-center gap-2.5 text-[13.5px]">
              <input
                type="radio"
                name={name}
                value={option.value}
                checked={value?.date_order === option.value}
                onChange={() => onChange({ date_order: option.value })}
                className="h-4 w-4 accent-brand"
              />
              <span>{option.label}</span>
            </label>
          ))}
        </div>
      </fieldset>
    );
  }

  return (
    <fieldset className="mt-3 rounded-lg border border-line bg-raised p-3">
      <legend className="px-1 text-[13px] font-medium">{form.question}</legend>
      <div className="mt-1 grid gap-3 sm:grid-cols-2">
        {(form.fields ?? []).map((field) => {
          const id = `${decisionId}-${field.name}`;
          const multiline = field.name === "allowed" || field.name === "mappings" || field.name === "placeholders";
          return (
            <label key={field.name} className={multiline ? "sm:col-span-2" : undefined} htmlFor={id}>
              <span className="mb-1.5 block text-[12.5px] text-muted">{field.label}</span>
              {multiline ? (
                <textarea
                  id={id}
                  rows={3}
                  value={String(value?.[field.name] ?? "")}
                  onChange={(event) => onChange({ ...(value ?? {}), [field.name]: event.target.value })}
                  className="w-full rounded-md border border-line bg-surface px-2.5 py-2 text-[13.5px] outline-none focus-visible:border-brand"
                />
              ) : (
                <Input
                  id={id}
                  placeholder={field.placeholder}
                  value={String(value?.[field.name] ?? "")}
                  onChange={(event) => onChange({ ...(value ?? {}), [field.name]: event.target.value })}
                />
              )}
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}

function Examples({ examples }: { examples: Decision["examples"] }) {
  if (!examples?.length) return null;
  return (
    <div className="mt-3 overflow-hidden rounded-lg border border-line">
      <table className="w-full text-[12.5px]">
        <caption className="sr-only">Examples of this change</caption>
        <thead>
          <tr className="bg-raised text-muted">
            <th scope="col" className="px-3 py-1.5 text-left font-medium">Now</th>
            <th scope="col" className="px-3 py-1.5 text-left font-medium">After</th>
          </tr>
        </thead>
        <tbody className="font-mono">
          {examples.map((example, index) => (
            <tr key={index} className="border-t border-line">
              <td className="px-3 py-1.5 text-muted">{example.before ?? "—"}</td>
              <td className="px-3 py-1.5">{example.after ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Row({
  decision, checked, answer, onToggle, onAnswer,
}: {
  decision: Decision;
  checked: boolean;
  answer: Record<string, unknown> | undefined;
  onToggle: (id: string, next: boolean) => void;
  onAnswer: (id: string, next: Record<string, unknown>) => void;
}) {
  const [showWhy, setShowWhy] = useState(false);
  const canTick = decision.selectable && Boolean(decision.fingerprint);

  return (
    <li className="flex gap-3 border-t border-line px-4 py-4 first:border-t-0">
      <Rail state={decision.state} />

      {canTick ? (
        <input
          type="checkbox"
          checked={checked}
          onChange={(event) => onToggle(decision.id, event.target.checked)}
          aria-label={`Include this change to ${decision.column ?? "the rows"}`}
          className="mt-0.5 h-4 w-4 shrink-0 accent-brand"
        />
      ) : (
        <span className="mt-0.5 w-4 shrink-0" />
      )}

      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
          <code className="text-[13px] font-semibold">{decision.column ?? "whole rows"}</code>
          {decision.protected && (
            <span className="rounded-full border border-line px-2 py-0.5 text-[11px] text-muted">
              protected
            </span>
          )}
          {decision.state === "blocked" && !decision.answered && (
            <span className="rounded-full border border-warn/45 bg-warn/12 px-2 py-0.5 text-[11px] text-warn">
              needs you
            </span>
          )}
        </div>

        <p className="mt-1 text-[14px] leading-snug">{decision.finding}</p>
        <p className="mt-1 text-[13.5px] leading-snug text-muted">
          <span className="text-fg">What it would do:</span> {decision.proposal}
        </p>

        {decision.reason && (
          <p className="mt-1 text-[12.5px] text-muted">{decision.reason}</p>
        )}

        {decision.answer_form && (
          <AnswerFields
            decisionId={decision.id}
            form={decision.answer_form}
            value={answer}
            onChange={(next) => onAnswer(decision.id, next)}
          />
        )}

        <Examples examples={decision.examples} />

        <button
          type="button"
          onClick={() => setShowWhy((open) => !open)}
          aria-expanded={showWhy}
          className="mt-2.5 text-[12.5px] text-muted underline decoration-line underline-offset-2 hover:text-fg"
        >
          {showWhy ? "Hide why" : "Why this matters"}
        </button>
        {showWhy && (
          <p className="mt-1.5 max-w-[68ch] text-[12.5px] leading-relaxed text-muted">
            {decision.why}
          </p>
        )}
      </div>
    </li>
  );
}

export function DecisionList({
  decisions, selected, answers, onToggle, onAnswer, onReplan, replanning,
}: {
  decisions: Decision[];
  selected: Set<string>;
  answers: AnswerMap;
  onToggle: (id: string, next: boolean) => void;
  onAnswer: (id: string, next: Record<string, unknown>) => void;
  onReplan: () => void;
  replanning: boolean;
}) {
  const unanswered = decisions.filter((item) => item.state === "blocked" && !item.fingerprint);
  const pendingAnswers = unanswered.filter((item) => answers[item.id]).length;

  return (
    <div className="flex flex-col gap-7">
      {GROUPS.map((group) => {
        const rows = decisions.filter((item) => item.state === group.state);
        if (!rows.length) return null;
        return (
          <section key={group.state} aria-labelledby={`group-${group.state}`}>
            <h3 id={`group-${group.state}`} className="text-[15px] font-semibold tracking-[-0.01em]">
              {group.title}
              <span className="ml-2 font-normal text-muted">{rows.length}</span>
            </h3>
            {group.blurb && (
              <p className="mt-1 max-w-[72ch] text-[13px] text-muted">{group.blurb}</p>
            )}

            <ul className="mt-3 overflow-hidden rounded-xl border border-line bg-surface">
              {rows.map((decision) => (
                <Row
                  key={decision.id}
                  decision={decision}
                  checked={selected.has(decision.id)}
                  answer={answers[decision.id]}
                  onToggle={onToggle}
                  onAnswer={onAnswer}
                />
              ))}
            </ul>

            {/* Answers only become rules when the engine has re-read the file
                with them in place, so say so rather than letting a filled-in
                box look like a change that is going to happen. */}
            {group.state === "blocked" && pendingAnswers > 0 && (
              <div className="mt-3 flex flex-wrap items-center gap-3 rounded-lg border border-brand/35 bg-brand/8 px-3.5 py-3">
                <p className="flex-1 text-[13px]">
                  {pendingAnswers === 1 ? "1 answer" : `${pendingAnswers} answers`} ready. The file
                  has to be read again with {pendingAnswers === 1 ? "it" : "them"} applied before
                  {pendingAnswers === 1 ? " it becomes" : " they become"} a change you can approve.
                </p>
                <Button variant="primary" onClick={onReplan} disabled={replanning}>
                  {replanning ? "Working…" : "Use these answers"}
                </Button>
              </div>
            )}
          </section>
        );
      })}
    </div>
  );
}
