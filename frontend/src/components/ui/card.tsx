import * as React from "react";
import { cn } from "@/lib/utils";

type Props = React.HTMLAttributes<HTMLDivElement>;
export const Card = React.forwardRef<HTMLDivElement, Props>(({ className, ...props }, ref) => (
  <section ref={ref} className={cn("rounded-xl border border-[#303846] bg-[#1a202b] shadow-[0_2px_12px_rgba(0,0,0,.12)]", className)} {...props} />
));
Card.displayName = "Card";
export const CardHeader = ({ className, ...props }: Props) => <div className={cn("p-5 pb-3", className)} {...props} />;
export const CardContent = ({ className, ...props }: Props) => <div className={cn("px-5 pb-5", className)} {...props} />;
export const CardTitle = ({ className, ...props }: React.HTMLAttributes<HTMLHeadingElement>) => <h2 className={cn("text-sm font-semibold text-[#f0f3f9]", className)} {...props} />;
export const CardDescription = ({ className, ...props }: React.HTMLAttributes<HTMLParagraphElement>) => <p className={cn("mt-1 text-xs leading-5 text-[#9faabb]", className)} {...props} />;
