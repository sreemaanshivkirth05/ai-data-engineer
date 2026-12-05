import { Link } from "react-router-dom";
import { Download } from "lucide-react";
import { useReports } from "@/hooks/queries";
import { Alert, Badge, Button, EmptyState, PageHeader, Panel, PanelBody, PanelHeader, Skeleton } from "@/components/ui/primitives";
import { fmtWhen } from "@/lib/format";
import { Markdown } from "@/components/ui/Markdown";

export default function Reports() {
  const { data, isLoading, isError } = useReports();
  const a = data?.analysis, r = data?.architecture;
  return (
    <>
      <PageHeader title="Reports" description="The most recent analysis and architecture results from this session, ready to download as Markdown." />
      {isError && <Alert tone="bad" title="Reports could not be loaded" className="mb-5">Check that the Studio server is running.</Alert>}
      {isLoading ? <Skeleton className="h-48" /> : (
        <div className="grid gap-6 lg:grid-cols-2">
          <Panel>
            <PanelHeader title="Analysis report" description={a ? `${a.dataset_name} · ${fmtWhen(a.generated_at)}` : undefined}
              actions={a && <Button size="sm" onClick={() => { window.location.href = "/download-analysis-report"; }}><Download className="size-3.5" /> Download</Button>} />
            <PanelBody>
              {!a ? <EmptyState title="No analysis yet" action={<Link to="/analyst" className="text-xs text-brand underline underline-offset-2">Ask the Analyst a question</Link>}>Reports appear here after your first analysis.</EmptyState> : (
                <div className="space-y-4">
                  <div><p className="text-xs text-muted">Question</p><p className="mt-1 text-sm">{a.question}</p></div>
                  <div><p className="text-xs text-muted">Direct answer</p><p className="mt-1 text-sm font-medium leading-6">{a.direct_answer || "—"}</p></div>
                  {a.executive_summary && <p className="text-sm leading-6 text-muted">{a.executive_summary}</p>}
                  <div className="flex flex-wrap gap-2">
                    {a.intent && <Badge>{a.intent}</Badge>}{a.target && <Badge tone="brand">{a.target}</Badge>}
                    <Badge>{(a.charts?.length ?? 0)} chart(s)</Badge>
                  </div>
                </div>
              )}
            </PanelBody>
          </Panel>
          <Panel>
            <PanelHeader title="Architecture report" description={r ? `${r.dataset_name} · ${fmtWhen(r.generated_at)}` : undefined}
              actions={r && <Button size="sm" onClick={() => { window.location.href = "/download-architecture-report"; }}><Download className="size-3.5" /> Download</Button>} />
            <PanelBody>
              {!r ? <EmptyState title="No architecture yet" action={<Link to="/architect" className="text-xs text-brand underline underline-offset-2">Design an architecture</Link>}>Reports appear here after you generate a design.</EmptyState> : (
                <div className="max-h-[420px] overflow-y-auto pr-2">
                  <Markdown>{r.data_contract || r.pipeline_architecture || "No content returned."}</Markdown>
                </div>
              )}
            </PanelBody>
          </Panel>
        </div>
      )}
    </>
  );
}
