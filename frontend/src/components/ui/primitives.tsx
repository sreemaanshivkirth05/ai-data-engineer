import * as React from "react";
import * as TabsPrimitive from "@radix-ui/react-tabs";
import { AlertTriangle, CheckCircle2, Info, XCircle } from "lucide-react";
import { cn } from "@/lib/utils";

/* ---------- Button ---------- */
type ButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "ghost" | "danger";
  size?: "md" | "sm" | "icon";
};
export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "secondary", size = "md", type = "button", ...props }, ref) => (
    <button
      ref={ref}
      type={type}
      className={cn(
        "inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-md font-medium transition-colors",
        "disabled:pointer-events-none disabled:opacity-50",
        variant === "primary" && "bg-brand text-brand-fg hover:bg-brand/90",
        variant === "secondary" && "border border-line bg-raised text-fg hover:border-muted/50",
        variant === "ghost" && "text-muted hover:bg-raised hover:text-fg",
        variant === "danger" && "border border-bad/40 bg-bad/10 text-bad hover:bg-bad/20",
        size === "md" && "h-9 px-4 text-sm",
        size === "sm" && "h-8 px-3 text-xs",
        size === "icon" && "size-9",
        className
      )}
      {...props}
    />
  )
);
Button.displayName = "Button";

/* ---------- Badge ---------- */
export type Tone = "neutral" | "ok" | "warn" | "bad" | "brand";
const toneClass: Record<Tone, string> = {
  neutral: "border-line text-muted",
  ok: "border-ok/40 bg-ok/10 text-ok",
  warn: "border-warn/40 bg-warn/10 text-warn",
  bad: "border-bad/40 bg-bad/10 text-bad",
  brand: "border-brand/40 bg-brand/10 text-brand"
};
export function Badge({ tone = "neutral", className, children }: { tone?: Tone; className?: string; children: React.ReactNode }) {
  return (
    <span className={cn("inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-2xs font-medium", toneClass[tone], className)}>
      {children}
    </span>
  );
}

/* ---------- Panel ---------- */
export function Panel({ className, children, ...rest }: React.HTMLAttributes<HTMLElement>) {
  return <section className={cn("rounded-lg border border-line bg-surface", className)} {...rest}>{children}</section>;
}
export function PanelHeader({ title, description, actions, className }: {
  title: React.ReactNode; description?: React.ReactNode; actions?: React.ReactNode; className?: string;
}) {
  return (
    <div className={cn("flex flex-wrap items-start justify-between gap-3 border-b border-line px-5 py-4", className)}>
      <div className="min-w-0">
        <h2 className="text-sm">{title}</h2>
        {description && <p className="mt-1 max-w-prose text-xs leading-5 text-muted">{description}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}
export const PanelBody = ({ className, children }: { className?: string; children: React.ReactNode }) => (
  <div className={cn("p-5", className)}>{children}</div>
);

/* ---------- Page header ---------- */
export function PageHeader({ title, description, actions }: {
  title: string; description?: string; actions?: React.ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <h1 className="text-2xl">{title}</h1>
        {description && <p className="mt-1.5 max-w-2xl text-sm leading-6 text-muted">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

/* ---------- Alert ---------- */
const alertIcon = { info: Info, ok: CheckCircle2, warn: AlertTriangle, bad: XCircle } as const;
export function Alert({ tone = "info", title, children, className }: {
  tone?: "info" | "ok" | "warn" | "bad"; title?: string; children?: React.ReactNode; className?: string;
}) {
  const Icon = alertIcon[tone];
  const color = tone === "info" ? "text-brand border-brand/30 bg-brand/5" :
    tone === "ok" ? "text-ok border-ok/30 bg-ok/5" :
    tone === "warn" ? "text-warn border-warn/30 bg-warn/5" : "text-bad border-bad/30 bg-bad/5";
  return (
    <div role={tone === "bad" ? "alert" : "status"} className={cn("flex gap-3 rounded-md border px-4 py-3", color, className)}>
      <Icon className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <div className="min-w-0 text-sm">
        {title && <p className="font-medium">{title}</p>}
        {children && <div className={cn("text-fg/85", title && "mt-0.5 text-xs leading-5")}>{children}</div>}
      </div>
    </div>
  );
}

/* ---------- Skeleton / Empty ---------- */
export const Skeleton = ({ className }: { className?: string }) => (
  <div aria-hidden="true" className={cn("relative overflow-hidden rounded bg-raised", className)}>
    <div className="absolute inset-y-0 w-1/3 animate-sweep bg-gradient-to-r from-transparent via-fg/5 to-transparent" />
  </div>
);
export function EmptyState({ icon: Icon, title, children, action }: {
  icon?: React.ComponentType<{ className?: string }>; title: string; children?: React.ReactNode; action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-line px-6 py-12 text-center">
      {Icon && <Icon className="size-6 text-muted" />}
      <p className="text-sm font-medium">{title}</p>
      {children && <p className="max-w-md text-xs leading-5 text-muted">{children}</p>}
      {action}
    </div>
  );
}

/* ---------- Stat ---------- */
export function Stat({ label, value, hint, tone }: { label: string; value: React.ReactNode; hint?: string; tone?: Tone }) {
  return (
    <div className="min-w-0 rounded-lg border border-line bg-surface px-4 py-3.5">
      <p className="text-xs text-muted">{label}</p>
      <p className={cn("num mt-1.5 truncate text-2xl font-medium", tone === "bad" && "text-bad", tone === "warn" && "text-warn", tone === "ok" && "text-ok")}>{value}</p>
      {hint && <p className="mt-1 text-2xs text-muted">{hint}</p>}
    </div>
  );
}

/* ---------- Form controls ---------- */
const controlBase = "w-full rounded-md border border-line bg-bg px-3 text-sm text-fg placeholder:text-muted/70 transition-colors hover:border-muted/50 focus-visible:border-brand disabled:opacity-50";
export const Input = React.forwardRef<HTMLInputElement, React.InputHTMLAttributes<HTMLInputElement>>(
  ({ className, ...p }, ref) => <input ref={ref} className={cn(controlBase, "h-9", className)} {...p} />
);
Input.displayName = "Input";
export const Textarea = React.forwardRef<HTMLTextAreaElement, React.TextareaHTMLAttributes<HTMLTextAreaElement>>(
  ({ className, ...p }, ref) => <textarea ref={ref} className={cn(controlBase, "min-h-[96px] py-2 leading-6", className)} {...p} />
);
Textarea.displayName = "Textarea";
export const Select = React.forwardRef<HTMLSelectElement, React.SelectHTMLAttributes<HTMLSelectElement>>(
  ({ className, ...p }, ref) => <select ref={ref} className={cn(controlBase, "h-9 pr-8", className)} {...p} />
);
Select.displayName = "Select";
export function Field({ label, hint, htmlFor, children, className }: {
  label: string; hint?: string; htmlFor?: string; children: React.ReactNode; className?: string;
}) {
  return (
    <div className={cn("space-y-1.5", className)}>
      <label htmlFor={htmlFor} className="block text-xs font-medium">{label}</label>
      {children}
      {hint && <p className="text-2xs leading-4 text-muted">{hint}</p>}
    </div>
  );
}

/* ---------- Tabs ---------- */
export const Tabs = TabsPrimitive.Root;
export const TabsList = React.forwardRef<HTMLDivElement, React.ComponentProps<typeof TabsPrimitive.List>>(
  ({ className, ...p }, ref) => (
    <TabsPrimitive.List ref={ref} className={cn("flex gap-1 overflow-x-auto border-b border-line", className)} {...p} />
  )
);
TabsList.displayName = "TabsList";
export const TabsTrigger = React.forwardRef<HTMLButtonElement, React.ComponentProps<typeof TabsPrimitive.Trigger>>(
  ({ className, ...p }, ref) => (
    <TabsPrimitive.Trigger
      ref={ref}
      className={cn(
        "-mb-px shrink-0 border-b-2 border-transparent px-3.5 py-2.5 text-sm text-muted transition-colors hover:text-fg",
        "data-[state=active]:border-brand data-[state=active]:font-medium data-[state=active]:text-fg",
        className
      )}
      {...p}
    />
  )
);
TabsTrigger.displayName = "TabsTrigger";
export const TabsContent = React.forwardRef<HTMLDivElement, React.ComponentProps<typeof TabsPrimitive.Content>>(
  ({ className, ...p }, ref) => <TabsPrimitive.Content ref={ref} className={cn("pt-5", className)} {...p} />
);
TabsContent.displayName = "TabsContent";

/* ---------- Data table ---------- */
export function DataTable({ columns, rows, empty = "No rows to display." , maxHeight }: {
  columns: Array<{ key: string; label: string; numeric?: boolean; render?: (row: Record<string, unknown>) => React.ReactNode }>;
  rows: Array<Record<string, unknown>>; empty?: string; maxHeight?: string;
}) {
  if (!rows.length) return <p className="px-1 py-6 text-center text-xs text-muted">{empty}</p>;
  return (
    <div className="overflow-auto rounded-md border border-line" style={{ maxHeight }}>
      <table className="w-full min-w-max text-left text-xs">
        <thead className="sticky top-0 bg-raised">
          <tr>
            {columns.map(c => (
              <th key={c.key} scope="col" className={cn("whitespace-nowrap border-b border-line px-3 py-2 font-medium text-muted", c.numeric && "text-right")}>{c.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className="border-b border-line/60 last:border-0 hover:bg-raised/50">
              {columns.map(c => (
                <td key={c.key} className={cn("max-w-[320px] truncate px-3 py-2", c.numeric && "num text-right")}>
                  {c.render ? c.render(row) : String(row[c.key] ?? "—")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
