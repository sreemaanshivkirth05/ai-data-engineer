import { BarChart3, Database, FileText, LayoutDashboard, Layers3, ServerCog, ShieldCheck } from "lucide-react";

import type { LucideIcon } from "lucide-react";

export const NAV: ReadonlyArray<{ to: string; label: string; icon: LucideIcon; end?: boolean; hint: string }> = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true, hint: "Dataset health and latest runs" },
  { to: "/datasets", label: "Datasets", icon: Database, hint: "Upload and inspect the active dataset" },
  { to: "/cleaner", label: "Data cleaner", icon: ShieldCheck, hint: "Validate, review and export clean data" },
  { to: "/jobs", label: "Large file scans", icon: ServerCog, hint: "Queue read-only validation of very large files" },
  { to: "/analyst", label: "Analyst", icon: BarChart3, hint: "Ask questions and get evidence-backed answers" },
  { to: "/architect", label: "Architect", icon: Layers3, hint: "Design pipelines, storage and governance" },
  { to: "/reports", label: "Reports", icon: FileText, hint: "Download the latest analysis and architecture" }
];
