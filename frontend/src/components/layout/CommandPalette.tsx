import { useEffect, useMemo, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { Moon, Search, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useTheme } from "@/hooks/useTheme";
import { cn } from "@/lib/utils";
import { NAV } from "./nav";

type Item = { id: string; label: string; hint: string; icon: React.ComponentType<{ className?: string }>; run: () => void };

export function CommandPalette({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { toggle } = useTheme();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);

  const items: Item[] = useMemo(() => [
    ...NAV.map(n => ({ id: n.to, label: `Go to ${n.label}`, hint: n.hint, icon: n.icon, run: () => navigate(n.to) })),
    { id: "theme", label: "Toggle light or dark theme", hint: "Saved for next time", icon: Moon, run: toggle },
    {
      id: "clear", label: "Clear active dataset", hint: "Removes the dataset from this session", icon: Trash2,
      run: async () => {
        try { await api.clearDataset(); qc.removeQueries({ queryKey: ["cleanResult"] }); await qc.invalidateQueries(); toast.success("Active dataset cleared"); }
        catch { toast.error("Could not clear the dataset. Try again."); }
      }
    }
  ], [navigate, toggle, qc]);

  const results = items.filter(i => (i.label + " " + i.hint).toLowerCase().includes(query.toLowerCase()));
  useEffect(() => { setActive(0); }, [query]);
  useEffect(() => { if (!open) setQuery(""); }, [open]);

  const choose = (item?: Item) => { if (!item) return; onOpenChange(false); void item.run(); };

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[70] bg-black/60" />
        <Dialog.Content aria-describedby={undefined}
          className="fixed left-1/2 top-[14vh] z-[71] w-[calc(100vw-2rem)] max-w-lg -translate-x-1/2 overflow-hidden rounded-lg border border-line bg-surface shadow-2xl">
          <Dialog.Title className="sr-only">Command palette</Dialog.Title>
          <div className="flex items-center gap-3 border-b border-line px-4">
            <Search className="size-4 text-muted" aria-hidden="true" />
            <input autoFocus value={query} onChange={e => setQuery(e.target.value)} placeholder="Search pages and actions"
              aria-label="Search pages and actions"
              onKeyDown={e => {
                if (e.key === "ArrowDown") { e.preventDefault(); setActive(a => Math.min(a + 1, results.length - 1)); }
                if (e.key === "ArrowUp") { e.preventDefault(); setActive(a => Math.max(a - 1, 0)); }
                if (e.key === "Enter") choose(results[active]);
              }}
              className="h-12 flex-1 bg-transparent text-sm outline-none placeholder:text-muted" />
          </div>
          <ul role="listbox" className="max-h-80 overflow-y-auto p-2">
            {results.length === 0 && <li className="px-3 py-6 text-center text-xs text-muted">Nothing matches “{query}”.</li>}
            {results.map((item, i) => (
              <li key={item.id} role="option" aria-selected={i === active}>
                <button onMouseEnter={() => setActive(i)} onClick={() => choose(item)}
                  className={cn("flex w-full items-center gap-3 rounded-md px-3 py-2 text-left", i === active && "bg-raised")}>
                  <item.icon className="size-4 shrink-0 text-muted" />
                  <span className="min-w-0">
                    <span className="block text-sm">{item.label}</span>
                    <span className="block truncate text-2xs text-muted">{item.hint}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
