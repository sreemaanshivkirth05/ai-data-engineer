import { Toaster as Sonner } from "sonner";
import { useTheme } from "@/hooks/useTheme";

export function Toaster() {
  const { theme } = useTheme();
  return (
    <Sonner theme={theme} position="bottom-right" closeButton
      toastOptions={{ style: { background: "hsl(var(--surface))", border: "1px solid hsl(var(--line))", color: "hsl(var(--fg))" } }} />
  );
}
