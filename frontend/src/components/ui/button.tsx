import * as React from "react";
import { cn } from "@/lib/utils";

type ButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "default" | "secondary" | "ghost";
  size?: "default" | "sm" | "icon";
};

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "default", size = "default", type = "button", ...props }, ref) => (
    <button ref={ref} type={type}
      className={cn(
        "inline-flex shrink-0 items-center justify-center gap-2 rounded-md font-medium transition-colors disabled:pointer-events-none disabled:opacity-60",
        "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
        variant === "default" && "bg-[#367de8] text-white hover:bg-[#2f6fd1]",
        variant === "secondary" && "border border-[#394252] bg-[#252c39] text-[#dbe3ee] hover:bg-[#2e3747]",
        variant === "ghost" && "text-[#adbacb] hover:bg-[#252e3d] hover:text-white",
        size === "default" && "h-10 px-4 text-sm",
        size === "sm" && "h-8 px-3 text-xs",
        size === "icon" && "size-9 p-2",
        className
      )} {...props} />
  )
);
Button.displayName = "Button";
