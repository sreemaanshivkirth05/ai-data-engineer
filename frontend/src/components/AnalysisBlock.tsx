import { lazy, Suspense } from "react";
import type { AnalysisReport, ChartSpec } from "@/lib/types";
import { Badge, Panel, PanelBody, PanelHeader, Skeleton } from "@/components/ui/primitives";
import { fmtValue, humanize } from "@/lib/format";

const EChart = lazy(() => import("@/components/charts/EChart"));

function ChartCard({ chart, tall }: { chart: ChartSpec; tall?: boolean }) {
  return (
    <Panel>
      <PanelHeader title={chart.title} description={chart.description} />
      <PanelBody>
        <Suspense fallback={<Skeleton className="h-[300px] w-full" />}>
          <EChart option={chart.option} height={tall ? 380 : 300} label={chart.title} />
        </Suspense>
      </PanelBody>
    </Panel>
  );
}

function List({ title, items }: { title: string; items?: string[] }) {
  if (!items?.length) return null;
  return (
    <Panel>
      <PanelHeader title={title} />
      <PanelBody><ul className="list-disc space-y-2 pl-5 text-sm leading-6">{items.map((x, i) => <li key={i}>{x}</li>)}</ul></PanelBody>
    </Panel>
  );
}

export function AnalysisBlock({ report, number, onFollowUp }: {
  report: AnalysisReport; number: number; onFollowUp?: (q: string) => void;
}) {
  const charts = report.charts ?? [];
  const primary = charts.find(c => c.primary) ?? charts[0];
  const rest = charts.filter(c => c !== primary);
  const kpis = Object.entries(report.kpis ?? {}).filter(([, v]) => v !== null && typeof v !== "object");
  const paragraphs = report.narrative?.paragraphs ?? [];

  return (
    <article className="space-y-5" aria-label={`Answer ${number}`}>
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="brand">Question {number}</Badge>
        <h2 className="text-base">{report.question}</h2>
      </div>

      <div className="rounded-lg border border-brand/30 bg-brand/5 px-6 py-5">
        <p className="text-xs font-medium text-brand">Direct answer</p>
        <p className="mt-2 max-w-3xl text-lg font-medium leading-7">{report.direct_answer || "No direct answer could be produced for this question."}</p>
        {report.executive_summary && <p className="mt-3 max-w-3xl text-sm leading-6 text-muted">{report.executive_summary}</p>}
      </div>

      {report.show_kpis && kpis.length > 0 && (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {kpis.map(([k, v]) => (
            <div key={k} className="min-w-0 rounded-lg border border-line bg-surface px-4 py-3">
              <p className="truncate text-xs text-muted" title={humanize(k)}>{humanize(k)}</p>
              <p className="num mt-1 truncate text-xl font-medium">{fmtValue(v)}</p>
            </div>
          ))}
        </div>
      )}

      {primary && <ChartCard chart={primary} tall />}
      {rest.length > 0 && <div className="grid gap-5 lg:grid-cols-2">{rest.map((c, i) => <ChartCard key={i} chart={c} />)}</div>}

      {!!report.top_insights?.length && (
        <div>
          <h3 className="mb-2 text-sm">Key findings</h3>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {report.top_insights.map((ins, i) => (
              <div key={i} className="rounded-lg border border-line bg-surface p-4">
                <p className="truncate text-xs text-muted" title={ins.title}>{ins.title}</p>
                <p className="num mt-1 text-lg font-medium">{fmtValue(ins.value)}</p>
                {ins.detail && <p className="mt-1 text-xs leading-5 text-muted">{ins.detail}</p>}
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="grid gap-5 lg:grid-cols-3">
        <List title="Business impact" items={report.business_impact} />
        <List title="Recommended actions" items={report.recommended_actions} />
        <List title="Risks and limitations" items={report.risks_or_limitations} />
      </div>

      {paragraphs.length > 0 && (
        <Panel>
          <PanelHeader title={report.narrative?.title || "Narrative"} description={report.narrative?.summary} />
          <PanelBody className="space-y-3 text-sm leading-6">{paragraphs.map((p, i) => <p key={i} className="max-w-prose">{p}</p>)}</PanelBody>
        </Panel>
      )}

      {!!report.follow_up_questions?.length && onFollowUp && (
        <div>
          <h3 className="mb-2 text-sm">Ask next</h3>
          <div className="flex flex-wrap gap-2">
            {report.follow_up_questions.map((q, i) => (
              <button key={i} onClick={() => onFollowUp(q)}
                className="rounded-md border border-line bg-surface px-3 py-2 text-left text-xs transition-colors hover:border-brand/60 hover:text-brand">{q}</button>
            ))}
          </div>
        </div>
      )}

      <details className="rounded-md border border-line">
        <summary className="cursor-pointer px-4 py-3 text-xs font-medium text-muted hover:text-fg">How this was computed</summary>
        <dl className="grid gap-x-8 gap-y-3 border-t border-line p-4 text-xs sm:grid-cols-2">
          {([["Intent", report.intent], ["Target measure", report.target], ["Aggregation", report.aggregation],
            ["Time column", report.time_column], ["Drivers", report.drivers?.join(", ")], ["Goal", report.question_goal]] as const)
            .filter(([, v]) => v).map(([k, v]) => (
              <div key={k}><dt className="text-muted">{k}</dt><dd className="mt-0.5">{humanize(String(v))}</dd></div>
            ))}
        </dl>
      </details>
    </article>
  );
}
