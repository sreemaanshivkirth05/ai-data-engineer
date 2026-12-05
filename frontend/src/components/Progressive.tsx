import { Loader2 } from "lucide-react";
import { useElapsed } from "@/hooks/useStash";

export function Progressive({ stages, label }: { stages: string[]; label: string }) {
  const s = useElapsed(true);
  const stage = stages[Math.min(stages.length - 1, Math.floor(s / 6))];
  return (
    <div role="status" aria-live="polite" className="flex items-center gap-3 rounded-lg border border-line bg-surface px-5 py-4">
      <Loader2 className="size-4 animate-spin text-brand" aria-hidden="true" />
      <div className="min-w-0">
        <p className="text-sm font-medium">{label}</p>
        <p className="text-xs text-muted">{stage} <span className="num">· {s}s</span></p>
      </div>
    </div>
  );
}
