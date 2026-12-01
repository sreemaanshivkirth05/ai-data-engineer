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
/** Version 1 of the backend's privacy-minimal Cleaner presentation contract. */
export type DateContractResult = {
  rule_id: string;
  column: string;
  format: string;
  status: "valid" | "violations" | "no_values";
  checked_rows: number;
  valid_rows: number;
  invalid_rows: number;
  missing_rows: number;
  example_invalid_rows: number[];
  changes_applied: false;
  source_values_preserved: true;
};

export type BusinessContractResult = {
  rule_id: string;
  title: string;
  column: string;
  status: "valid" | "violations" | "no_values";
  detail: string;
  checked_rows: number;
  valid_rows: number;
  invalid_rows: number;
  missing_rows: number;
  candidate_rows: number;
  columns?: string[];
  duplicate_groups?: number;
  duplicate_key_rows?: number;
  extra_occurrences?: number;
  below_minimum?: number;
  above_maximum?: number;
  unparseable_rows?: number;
  placeholder_rows?: number;
  undeclared_blank_rows?: number;
  unverified_numeric_rows?: number;
  example_candidate_rows?: number[];
  example_invalid_rows: number[];
  changes_applied: false;
};

export type CleanerPlannerStatus = {
  mode: "ai" | "deterministic";
  requested_ai: boolean;
  diagnostic?: string;
  elapsed_ms?: number;
  provider: string;
  reason: string;
  omitted_steps: number;
  omitted_issues: number;
  omitted_checks: number;
  metadata_only: boolean;
};

export type CleaningRunStatus = {
  schema_version: 1 | 2;
  status: "validated" | "validated_pending_review" | "failed";
  headline: string;
  description: string;
  run_id: string | null;
  applied_steps: number;
  converted_cells?: number;
  execution_engine?: string;
  output_format?: string | null;
  resource_usage?: {rows: number; columns: number; dataframe_bytes: number; engine: string; limits: Record<string, number>} | null;
  date_contract?: DateContractResult | null;
  business_contracts?: BusinessContractResult[];
  spreadsheet_risk_detected?: boolean;
  source_warnings?: string[];
  review_required_steps: number;
  reviewable_steps?: number;
  approved_steps?: number;
  approved_cells?: number;
  policy_version?: string;
  failed_steps: number;
  changes_applied: boolean;
  source_issue_count: number;
  planner_issue_count: number;
  planner_status?: CleanerPlannerStatus | null;
  quality_assessed: boolean;
  business_quality: "not_assessed";
  can_approve: boolean;
  can_rollback?: boolean;
  rolled_back?: boolean;
  validation_passed: boolean;
  completed_at: string;
};
export type StudioOverview = {
  dataset: DatasetInfo | null;
  missing_by_column: MissingColumn[];
  latest_cleaning_run: CleaningRunStatus | null;
  latest_cleaner_job?: {id: string; artifacts_retired?: boolean; kind?: string; result?: {approved?: boolean; duplicate_rows_removed?: number; filled_cells?: number} | null; state: string; stage: string; rows_processed: number; attempt: number; cancel_requested: boolean; error: string | null} | null;
  studio_access?: {mode: 'authenticated' | 'local_session'; account: string | null; role: 'analyst' | 'approver' | null; can_review: boolean};
  latest_stream_scan?: {rows: number; columns: number; quarantine_rows: number; duplicate_key_rows: number; range_violations: number; changes_applied: false} | null;
  latest_analysis_available: boolean;
  latest_architecture_available: boolean;
  updated_at: string | null;
  message: string | null;
};

export const emptyOverview: StudioOverview = {
  dataset: null,
  missing_by_column: [],
  latest_cleaning_run: null,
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
