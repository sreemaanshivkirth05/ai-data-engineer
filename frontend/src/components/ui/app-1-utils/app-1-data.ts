export type DatasetInfo = {
  name: string;
  format: string | null;
  size_kb: number | null;
  rows: number | null;
  columns: number | null;
  duplicate_rows: number | null;
  missing_pct: number | null;
};
export type MissingColumn = { name: string; missing: number };
export type StudioOverview = {
  dataset: DatasetInfo | null;
  missing_by_column: MissingColumn[];
  latest_analysis_available: boolean;
  latest_architecture_available: boolean;
  updated_at: string | null;
  message: string | null;
};

export const emptyOverview: StudioOverview = {
  dataset: null,
  missing_by_column: [],
  latest_analysis_available: false,
  latest_architecture_available: false,
  updated_at: null,
  message: null
};

export async function fetchStudioOverview(signal?: AbortSignal): Promise<StudioOverview> {
  const response = await fetch("/api/studio/overview", {
    credentials: "same-origin",
    cache: "no-store",
    signal
  });
  if (!response.ok) throw new Error("Unable to fetch your current workspace");
  return (await response.json()) as StudioOverview;
}

export function workspaceHref(route: string): string {
  if (route.startsWith("/studio")) return route;
  const origin: string = import.meta.env.VITE_BACKEND_ORIGIN || (import.meta.env.DEV ? "http://localhost:8000" : "");
  return origin + route;
}
