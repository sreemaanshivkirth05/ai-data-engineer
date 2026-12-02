import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Download, Layers3 } from "lucide-react";
import { api } from "@/lib/api";
import { displayName } from "@/lib/format";
import type { ArchitectResult } from "@/lib/types";
import { useOverview } from "@/hooks/queries";
import { useStash } from "@/hooks/useStash";
import {
  Alert, Badge, Button, EmptyState, Field, PageHeader, Panel, PanelBody, PanelHeader, Tabs, TabsContent, TabsList, TabsTrigger, Textarea
} from "@/components/ui/primitives";
import { Markdown } from "@/components/ui/Markdown";
import { Progressive } from "@/components/Progressive";
import Mermaid from "@/components/charts/Mermaid";

const SECTIONS: Array<{ key: keyof ArchitectResult; label: string }> = [
  { key: "data_contract", label: "Data contract" }, { key: "pipeline_architecture", label: "Ingestion" },
  { key: "storage", label: "Storage" }, { key: "orchestration", label: "Orchestration" },
  { key: "security", label: "Security & governance" }, { key: "cost", label: "Cost" }
];

export default function Architect() {
  const qc = useQueryClient();
  const { data: overview } = useOverview();
  const [result, setResult] = useStash<ArchitectResult | null>("architect-result", null);
  const [requirements, setRequirements] = useState("");
  const ds = overview?.dataset;

  const design = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.set("requirements", requirements.trim());
      return api.design(form);
    },
    onSuccess: async r => {
      setResult(r);
      await qc.invalidateQueries({ queryKey: ["overview"] });
      await qc.invalidateQueries({ queryKey: ["reports"] });
    }
  });

  const empty = (r: ArchitectResult) => !SECTIONS.some(s => String(r[s.key] ?? "").trim()) && !r.diagram;

  return (
    <>
      <PageHeader title="Architect" description="Describe what the business needs. You get a data contract, pipeline, storage layout, security model, cost estimate and diagram." />
      <div className="space-y-6">
        <Panel>
          <PanelHeader title="Business requirements"
            description="Include sources, volumes, freshness needs, consumers and compliance constraints. Specific inputs produce specific designs." />
          <PanelBody className="space-y-4">
            <Field label="Requirements" htmlFor="requirements">
              <Textarea id="requirements" value={requirements} onChange={e => setRequirements(e.target.value)} disabled={design.isPending}
                className="min-h-[140px]"
                placeholder="E-commerce company with web, payments and shipping data. Daily executive dashboards, near-real-time fraud alerts, EU customer data, 3 years of history." />
            </Field>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="text-xs text-muted">
                {ds ? <>Using the active dataset <Badge tone="ok">{displayName(ds.name)}</Badge> to ground the design.</> :
                  <>No dataset is active, so the design uses your requirements only. <Link to="/datasets" className="text-brand underline underline-offset-2">Load a dataset</Link></>}
              </p>
              <Button variant="primary" disabled={!requirements.trim() || design.isPending} onClick={() => design.mutate()}>
                <Layers3 className="size-4" /> {design.isPending ? "Designing…" : "Design architecture"}
              </Button>
            </div>
          </PanelBody>
        </Panel>

        {design.isPending && <Progressive label="Designing your architecture" stages={[
          "Detecting the business domain…", "Drafting the data contract…", "Choosing ingestion and storage patterns…",
          "Reviewing security and governance…", "Estimating cost and drawing the diagram…"]} />}
        {design.isError && <Alert tone="bad" title="The architecture could not be generated">{(design.error as Error).message}</Alert>}

        {result && !design.isPending && (empty(result) ? (
          <EmptyState icon={Layers3} title="The pipeline returned no content">Try adding more detail to the requirements, then run it again.</EmptyState>
        ) : (
          <Panel>
            <PanelHeader title="Architecture proposal"
              description={result.domain ? `Detected domain: ${result.domain}` : undefined}
              actions={<Button size="sm" onClick={() => { window.location.href = "/download-architecture-report"; }}><Download className="size-3.5" /> Download Markdown</Button>} />
            <PanelBody>
              <Tabs defaultValue={result.diagram ? "diagram" : "data_contract"}>
                <TabsList aria-label="Architecture sections">
                  {result.diagram && <TabsTrigger value="diagram">Diagram</TabsTrigger>}
                  {SECTIONS.map(s => <TabsTrigger key={s.key} value={s.key}>{s.label}</TabsTrigger>)}
                </TabsList>
                {result.diagram && (
                  <TabsContent value="diagram">
                    <Mermaid source={result.diagram} />
                  </TabsContent>
                )}
                {SECTIONS.map(s => (
                  <TabsContent key={s.key} value={s.key}>
                    {String(result[s.key] ?? "").trim() ? <Markdown>{String(result[s.key])}</Markdown>
                      : <EmptyState title={`No ${s.label.toLowerCase()} returned`}>This section was empty for this run.</EmptyState>}
                  </TabsContent>
                ))}
              </Tabs>
            </PanelBody>
          </Panel>
        ))}
      </div>
    </>
  );
}
