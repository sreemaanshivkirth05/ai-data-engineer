import { createContext, useContext, useEffect, useState, type ReactNode, type HTMLAttributes, type ComponentProps } from "react";
import { Menu } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

type SidebarState = { open: boolean; setOpen: (open: boolean) => void };
const Context = createContext<SidebarState | null>(null);

export function useStudioSidebar(): SidebarState {
  const context = useContext(Context);
  if (!context) throw new Error("Sidebar components require SidebarProvider");
  return context;
}

export function SidebarProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  return <Context.Provider value={{ open, setOpen }}>
    <div className="flex min-h-screen bg-[#141922] text-[#e6ebf3]">{children}</div>
  </Context.Provider>;
}

export function SidebarTrigger({ className, ...props }: Omit<ComponentProps<typeof Button>, "onClick">) {
  const { setOpen } = useStudioSidebar();
  return <Button size="icon" variant="ghost" className={cn("lg:hidden", className)}
    onClick={() => setOpen(true)} aria-label="Open navigation" {...props}><Menu className="size-5"/></Button>;
}

export function SidebarInset({ className, ...props }: HTMLAttributes<HTMLElement>) {
  return <main className={cn("min-w-0 flex-1", className)} {...props} />;
}
