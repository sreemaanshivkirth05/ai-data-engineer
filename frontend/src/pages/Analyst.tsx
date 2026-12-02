import { useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Send, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { displayName } from "@/lib/format";
import type { AnalysisReport } from "@/lib/types";
import { useOverview } from "@/hooks/queries";
import { useStash } from "@/hooks/useStash";
import { Alert, Badge, Button, PageHeader, Panel, PanelBody, PanelHeader, Textarea } from "@/components/ui/primitives";
import { UploadCard } from "@/components/UploadCard";
import { Progressive } from "@/components/Progressive";
import { AnalysisBlock } from "@/components/AnalysisBlock";

const STARTERS = [
  "Which categories contribute the most to total revenue?",
  "How has performance changed over time?",
  "What drives the biggest differences in the main metric?"
];

export default function Analyst() {
  const qc = useQueryClient();
  const { data: overview } = useOverview();
  const [thread, setThread] = useStash<AnalysisReport[]>("analyst-thread", []);
  const [question, setQuestion] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  const ds = overview?.dataset;

  const ask = useMutation({
    mutationFn: async (q: string) => {
      const form = new FormData();
      form.set("question", q);
      form.set("question_history", JSON.stringify(thread.map(t => t.question)));
      const report = await api.analyze(form);
      if (report.error) throw new Error(report.error);
      return report;
    },
    onSuccess: async report => {
      setThread(prev => [report, ...prev]);
      setQuestion("");
      await qc.invalidateQueries({ queryKey: ["overview"] });
      await qc.invalidateQueries({ queryKey: ["reports"] });
    }
  });

  const submit = (q = question) => {
    const text = q.trim();
    if (!text || ask.isPending || !ds) return;
    setQuestion(text);
    ask.mutate(text);
  };

  return (
    <>
      <PageHeader title="Analyst" description="Ask a question in plain language. Answers are computed from the dataset, with the evidence shown beside them."
        actions={thread.length > 0 && <Button size="sm" variant="ghost" onClick={() => setThread([])}><Trash2 className="size-3.5" /> Clear conversation</Button>} />
      <div className="space-y-6">
        {!ds ? (
          <Panel>
            <PanelHeader title="Load a dataset first" description="The Analyst answers questions about the active dataset." />
            <PanelBody><UploadCard /></PanelBody>
          </Panel>
        ) : (
          <Panel>
            <PanelBody className="space-y-3">
              <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
                Asking about <Badge tone="ok">{displayName(ds.name)}</Badge>
                {ds.rows !== null && <span className="num">{ds.rows?.toLocaleString()} rows × {ds.columns} columns</span>}
                <Link to="/datasets" className="ml-auto text-brand underline underline-offset-2">Change dataset</Link>
              </div>
              <label htmlFor="question" className="sr-only">Your question</label>
              <Textarea id="question" ref={input} value={question} onChange={e => setQuestion(e.target.value)} disabled={ask.isPending}
                placeholder="Name the measure you care about, for example: which product line generates the most revenue?"
                onKeyDown={e => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); submit(); } }} />
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap gap-2">
                  {thread.length === 0 && STARTERS.map(s => (
                    <button key={s} onClick={() => { setQuestion(s); input.current?.focus(); }} disabled={ask.isPending}
                      className="rounded-full border border-line px-3 py-1 text-xs text-muted transition-colors hover:border-brand/60 hover:text-brand">{s}</button>
                  ))}
                </div>
                <Button variant="primary" disabled={!question.trim() || ask.isPending} onClick={() => submit()}>
                  <Send className="size-3.5" /> {ask.isPending ? "Analyzing…" : "Ask"} <kbd className="num hidden text-2xs opacity-70 sm:inline">Ctrl ↵</kbd>
                </Button>
              </div>
            </PanelBody>
          </Panel>
        )}

        {ask.isPending && <Progressive label="Analyzing your question" stages={[
          "Reading the dataset and understanding its columns…", "Choosing the right measure and method…",
          "Computing results and building charts…", "Writing up the findings…"]} />}
        {ask.isError && (
          <Alert tone="bad" title="The analysis could not finish">
            {(ask.error as Error).message}
            {/key|api/i.test((ask.error as Error).message) && " The analyst needs a configured model provider on the server."}
          </Alert>
        )}

        {thread.map((report, i) => (
          <div key={thread.length - i} className={i > 0 ? "border-t border-line pt-8" : ""}>
            <AnalysisBlock report={report} number={thread.length - i}
              onFollowUp={i === 0 ? q => { submit(q); } : undefined} />
          </div>
        ))}
        {thread.length === 0 && !ask.isPending && ds && (
          <p className="text-center text-xs text-muted">Answers appear here. Follow-up questions keep the context of earlier ones.</p>
        )}
      </div>
    </>
  );
}
