import * as React from "react";
import { cn } from "@/lib/utils";

type Props = React.HTMLAttributes<HTMLSpanElement> & { variant?: "default" | "outline" | "success" | "muted" };
export function Badge({ className, variant = "default", ...props }: Props) {
  return <span className={cn("inline-flex items-center rounded-md border px-2 py-1 text-[11px] font-medium",
    variant === "default" && "border-[#37557b] bg-[#203654] text-[#aacbfa]",
    variant === "outline" && "border-[#3a4452] bg-transparent text-[#aeb9c9]",
    variant === "success" && "border-[#2b6654] bg-[#1a4037] text-[#91dbc0]",
    variant === "muted" && "border-[#353d4c] bg-[#262d3a] text-[#a3adbd]",
    className)} {...props} />;
}
