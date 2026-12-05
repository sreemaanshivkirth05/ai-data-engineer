import { Ban } from "lucide-react";
import type { DeclinedCorrection } from "@/lib/types";
import { Panel, PanelBody, PanelHeader } from "@/components/ui/primitives";
import { fmtInt, humanize } from "@/lib/format";

/**
 * Corrections the engine found but refused to offer. Without this, a blocked
 * rule is indistinguishable from clean data: the review tab simply shows
 * nothing, and the reasonable conclusion is "there was nothing to fix".
 */
export function WithheldPanel({ items }: { items: DeclinedCorrection[] }) {
  if (!items.length) return null;
  return (
    <Panel>
      <PanelHeader
        title="Corrections that were found but not offered"
        description="These cells qualify for a rule, but the engine declined to propose it. Nothing was changed, and the counts below come from your data."
      />
      <PanelBody className="space-y-3">
        {items.map((item, i) => (
          <div key={`${item.column}-${i}`} className="flex gap-3 rounded-md border border-line bg-bg px-4 py-3">
            <Ban className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <p className="text-sm">
                <span className="num font-medium">{item.column}</span>
                <span className="text-muted"> · {humanize(item.action)}</span>
              </p>
              <p className="mt-1 text-xs leading-5 text-muted">{item.reason}</p>
            </div>
            {item.candidate_cells !== null && (
              <div className="shrink-0 text-right">
                <p className="num text-lg font-medium text-warn">{fmtInt(item.candidate_cells)}</p>
                <p className="text-2xs text-muted">cells affected</p>
              </div>
            )}
          </div>
        ))}
      </PanelBody>
    </Panel>
  );
}
