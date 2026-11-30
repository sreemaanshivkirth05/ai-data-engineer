import { cn } from "@/lib/utils";

export function Progress({ value, label, className }: { value: number; label: string; className?: string }) {
  const percent = Math.min(100, Math.max(0, Number.isFinite(value) ? value : 0));
  return <div role="progressbar" aria-label={label} aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}
    className={cn("h-1.5 overflow-hidden rounded-full bg-[#333d4b]", className)}>
    <div className="h-full rounded-full bg-[#5999ef]" style={{ width: String(percent) + "%" }} />
  </div>;
}
