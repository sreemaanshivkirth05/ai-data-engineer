import { useMemo, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Search, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useOverview } from "@/hooks/queries";
import { Alert, Badge, Button, DataTable, Input, PageHeader, Panel, PanelBody, PanelHeader, Skeleton, Stat } from "@/components/ui/primitives";
import { UploadCard } from "@/components/UploadCard";
import { fmtBytesKb, fmtInt, fmtPct } from "@/lib/format";

export default function Datasets() {
  const { data, isLoading } = useOverview();
  const qc = useQueryClient();
  const [filter, setFilter] = useState("");
  const ds = data?.dataset;
  const clear = useMutation({
    mutationFn: api.clearDataset,
    onSuccess: async () => { qc.removeQueries({ queryKey: ["cleanResult"] }); await qc.invalidateQueries(); toast.success("Active dataset cleared"); },
    onError: () => toast.error("Could not clear the dataset. Try again.")
  });
  const rows = useMemo(() => {
    const total = ds?.rows ?? 0;
    return (data?.missing_by_column ?? [])
      .filter(c => c.name.toLowerCase().includes(filter.toLowerCase()))
      .map(c => ({ ...c, pct: total ? (c.missing / total) * 100 : 0 }));
  }, [data, ds, filter]);

  return (
    <>
      <PageHeader title="Datasets" description="One dataset is active per session. Cleaning, analysis and architecture all read from it."
        actions={ds && <Button variant="danger" size="sm" disabled={clear.isPending} onClick={() => clear.mutate()}><Trash2 className="size-3.5" /> Clear dataset</Button>} />
      {isLoading ? <Skeleton className="h-40" /> : (
        <div className="space-y-6">
          {ds && (
            <>
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                <Stat label="Rows" value={fmtInt(ds.rows)} />
                <Stat label="Columns" value={fmtInt(ds.columns)} />
                <Stat label="File size" value={fmtBytesKb(ds.size_kb)} hint={ds.format ?? undefined} />
                <Stat label="Missing cells" value={fmtPct(ds.missing_pct, 2)} />
              </div>
              {data?.message && <Alert tone="warn">{data.message}</Alert>}
              <Panel>
                <PanelHeader title="Missing values by column" description="Counts of empty cells. Placeholder text such as “N/A” is counted only when it is a true null."
                  actions={
                    <div className="relative">
                      <Search className="pointer-events-none absolute left-2.5 top-2.5 size-3.5 text-muted" />
                      <Input value={filter} onChange={e => setFilter(e.target.value)} placeholder="Filter columns" aria-label="Filter columns" className="h-8 w-48 pl-8 text-xs" />
                    </div>} />
                <PanelBody>
                  <DataTable maxHeight="420px" empty="No columns match your filter."
                    columns={[
                      { key: "name", label: "Column" },
                      { key: "missing", label: "Missing rows", numeric: true, render: r => fmtInt(r.missing as number) },
                      { key: "pct", label: "Share", numeric: true, render: r => fmtPct(r.pct as number, 1) },
                      { key: "bar", label: "", render: r => (
                        <div className="h-1.5 w-32 overflow-hidden rounded bg-raised" aria-hidden="true">
                          <div className="h-full bg-brand" style={{ width: `${Math.min(100, r.pct as number)}%` }} />
                        </div>) },
                      { key: "status", label: "Status", render: r => <Badge tone={(r.missing as number) === 0 ? "ok" : (r.pct as number) > 20 ? "bad" : "warn"}>{(r.missing as number) === 0 ? "Complete" : (r.pct as number) > 20 ? "High" : "Some missing"}</Badge> }
                    ]}
                    rows={rows as unknown as Array<Record<string, unknown>>} />
                </PanelBody>
              </Panel>
            </>
          )}
          <Panel>
            <PanelHeader title={ds ? "Replace the active dataset" : "Upload a dataset"}
              description={<>Need to fix problems first? Use the <Link to="/cleaner" className="text-brand underline underline-offset-2">data cleaner</Link>, which publishes a validated copy as the new active dataset.</>} />
            <PanelBody><UploadCard /></PanelBody>
          </Panel>
        </div>
      )}
    </>
  );
}
