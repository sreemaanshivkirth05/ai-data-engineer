export type DatasetInfo = {
  name: string; format: string | null; size_kb: number | null;
  rows: number | null; columns: number | null;
  duplicate_rows: number | null; missing_pct: number | null;
};
export type MissingColumn = { name: string; missing: number };

export type StudioAccess = {
  mode: "authenticated" | "local_session";
  account: string | null;
  // Workspace roles, plus the two roles an operator-provisioned
  // token account can have.
  role: "owner" | "approver" | "viewer" | "analyst" | null;
  can_review: boolean;
  workspace?: string | null;
  workspace_id?: string | null;
  email_verified?: boolean | null;
  can_upload?: boolean;
  can_invite?: boolean;
};

/** Queued streaming validation job (backend: engineer_runtime/cleaner_jobs.py). */
export type CleanerJob = {
  id: string;
  kind: "validation" | "correction_preview" | string;
  state: "queued" | "running" | "succeeded" | "failed" | "cancelled" | string;
  stage: string;
  rows_processed: number;
  attempt: number;
  created_at: string | number;
  updated_at: string | number;
  cancel_requested: boolean;
  error: string | null;
  artifacts_retired: boolean;
  result: {
    rows?: number; columns?: number; quarantine_rows?: number; empty_cells?: number;
    duplicate_groups?: number; duplicate_key_rows?: number; missing_key_rows?: number;
    range_violations?: number; key_check_enabled?: boolean; range_check_enabled?: boolean;
    engine?: string; changes_applied?: boolean;
    output_rows?: number; duplicate_rows_removed?: number; filled_cells?: number;
    conflicting_key_groups?: number; business_keys?: string[];
    fill_column?: string; fill_value?: string;
    approved?: boolean; approved_by?: string; output_sha256?: string;
  } | null;
};
export type JobsResponse = {
  jobs: CleanerJob[];
  review_token: string;
  can_review: boolean;
  limits: { file_bytes: number; rows: number; columns: number; cells: number; disk_bytes: number };
};
export type StreamScan = NonNullable<CleanerJob["result"]>;

export type DateContractResult = {
  rule_id: string; column: string; format: string;
  status: "valid" | "violations" | "no_values";
  checked_rows: number; valid_rows: number; invalid_rows: number; missing_rows: number;
  example_invalid_rows: number[];
};

/** Privacy-minimal cleaner status contract (backend: engineer_runtime/cleaning_contract.py). */
export type CleaningRunStatus = {
  schema_version: number;
  status: "validated" | "validated_pending_review" | "failed";
  headline: string; description: string; run_id: string | null;
  applied_steps: number; converted_cells?: number; execution_engine?: string;
  output_format?: string | null; date_contract?: DateContractResult | null;
  spreadsheet_risk_detected?: boolean; source_warnings?: string[];
  review_required_steps: number; reviewable_steps?: number;
  approved_steps?: number; approved_cells?: number; policy_version?: string;
  can_rollback?: boolean; rolled_back?: boolean;
  declined_corrections?: DeclinedCorrection[];
  planner_status?: string | null; resource_usage?: Record<string, unknown> | null;
  business_contracts?: ContractResult[];
  failed_steps: number; changes_applied: boolean;
  source_issue_count: number; planner_issue_count: number;
  quality_assessed: boolean; business_quality: "not_assessed";
  can_approve: boolean; validation_passed: boolean; completed_at: string;
};

export type StudioOverview = {
  dataset: DatasetInfo | null;
  missing_by_column: MissingColumn[];
  latest_cleaning_run: CleaningRunStatus | null;
  latest_analysis_available: boolean;
  latest_architecture_available: boolean;
  latest_cleaner_job: CleanerJob | null;
  latest_stream_scan: StreamScan | null;
  studio_access: StudioAccess;
  updated_at: string | null;
  message: string | null;
};

export type PublicDataset = { name: string; source: string; size_kb: number | null; format: string | null };

export type ColumnProfile = {
  name: string; dtype: string; null_count: number; null_pct: number;
  unique_count: number; unique_ratio: number; is_candidate_key?: boolean;
  [key: string]: unknown;
};
export type QualityColumn = {
  column: string; physical_type: string; semantic_hint: string;
  semantic_confidence: string; semantic_evidence: string; protected: boolean;
  issues: Array<string | { type?: string; message?: string; [key: string]: unknown }>;
  recommendation?: string;
};
export type ReviewDecision = {
  index: number; fingerprint: string; action: string; column: string;
  decision: string; reason: string;
  candidate_rows?: number | null; impact_basis?: string; [key: string]: unknown;
};
export type CleanResult = {
  status: string; execution_outcome: string; publication_status: string;
  source_sha256: string; output_format: string; text_encoding: string;
  spreadsheet_risk_detected: boolean; source_warnings: string[];
  rows_before_cleaning: number; rows_after_cleaning: number; duplicates_removed: number;
  cleaning_summary: {
    outcome: string; execution_engine: string; converted_cells: number;
    applied_steps: number; review_required_steps: number; failed_steps: number;
    changed_columns: string[]; changes_applied: boolean; validation_passed: boolean;
    reviewable_steps?: number;
  };
  dataset_profile: {
    row_count: number; column_count: number; duplicate_rows: number;
    overall_missing_pct: number; column_profiles: ColumnProfile[];
  };
  quality_diagnostics: { columns: QualityColumn[]; requires_review: boolean };
  cleaning_preview: { reviews: ReviewDecision[]; source_unchanged: boolean };
  cleaning_validation: {
    passed: boolean; errors: string[]; rows_before: number; rows_after: number;
    columns_preserved: boolean; protected_columns: string[]; changed_columns: string[];
    failed_steps: number; review_required_steps: number; applied_steps: number;
  };
  cleaning_audit: { run_id: string; steps: unknown[]; execution: ReviewDecision[] };
  cleaning_plan: {
    issues: Array<{ column: string; issue_type: string; severity: string; recommendation: string }>;
    cleaning_steps: Array<{ action: string; column: string; reason: string; parameters?: Record<string, unknown> }>;
    validation_checks: string[];
  };
  cleaning_ui: CleaningRunStatus;
  declined_corrections?: DeclinedCorrection[];
  business_contracts?: ContractResult[];
  date_contract?: ContractResult | null;
  dataset_profile_markdown?: string;
  preview_before: Array<Record<string, unknown>>;
  preview_after: Array<Record<string, unknown>>;
  download_url: string;
  dataset: PublicDataset | null;
};

/** A correction the engine deliberately did not offer, with a grounded count. */
export type DeclinedCorrection = {
  action: string; column: string; reason: string; candidate_cells: number | null;
};

export type ReviewChoice = {
  column: string; action: string; fingerprint: string; candidate_cells: number;
  examples?: Array<{ row: number; before: string; after: string }>;
};
export type ContractResult = {
  rule_id: string; title?: string; column: string;
  status: "valid" | "violations" | "no_values";
  checked_rows: number; valid_rows: number; invalid_rows: number; missing_rows: number;
  example_invalid_rows: number[]; detail?: string; candidate_rows?: number;
};
export type ReviewData = {
  run_id: string; token: string; choices: ReviewChoice[];
  can_rollback?: boolean; rolled_back?: boolean; expired?: boolean;
  approved_steps: number; approved_cells: number; policy_version: string;
  events: Array<{ at: string; actor: string; changed_cells: number; fingerprint: string; policy_version: string }>;
};

export type Insight = { title: string; value: string | number; detail?: string; type?: string };
export type ChartSpec = {
  type: string; title: string; description?: string; role?: string;
  primary?: boolean; option: Record<string, unknown>;
};
export type AnalysisReport = {
  question: string; intent?: string; question_goal?: string; target?: string;
  direct_answer?: string; executive_summary?: string;
  show_kpis?: boolean; kpis?: Record<string, unknown>;
  drivers?: string[]; aggregation?: string; time_column?: string;
  top_insights?: Insight[]; business_impact?: string[]; recommended_actions?: string[];
  risks_or_limitations?: string[]; follow_up_questions?: string[];
  charts?: ChartSpec[];
  narrative?: { title?: string; summary?: string; paragraphs?: string[] };
  story?: { title?: string; headline?: string; key_points?: string[]; business_view?: string[] };
  data_quality_summary?: Record<string, unknown>;
  dataset_summary?: Record<string, unknown>;
  active_dataset?: PublicDataset;
  error?: string;
};

export type ArchitectResult = {
  domain?: string; data_contract: string; pipeline_architecture: string; storage: string;
  orchestration: string; security: string; cost: string; diagram: string;
  dataset: PublicDataset | null; generated_at?: string | null;
};
export type StoredAnalysis = Omit<AnalysisReport, "narrative" | "story"> & {
  generated_at: string; dataset_name: string; narrative_summary?: string;
  story_headline?: string; quality?: Record<string, unknown>;
};
export type StoredArchitecture = ArchitectResult & { generated_at: string; dataset_name: string };
export type ReportsResponse = { analysis: StoredAnalysis | null; architecture: StoredArchitecture | null };

// ---------------------------------------------------------------------------
// The plain-English cleaning flow.
// A decision's `state` is the whole substance of the review screen:
//   ready      ticked, will run when you submit
//   blocked    you asked for it, but the engine needs an answer first
//   offered    found, but you did not ask for it
//   protected  will not be changed, whoever asks
//   excluded   you said to leave this one alone
export type DecisionState =
  | "ready" | "blocked" | "offered" | "protected" | "excluded"
  // asked for, and this engine has no verified way to do it
  | "unsupported"
  // applied during this run, and still undoable
  | "done";

export type AnswerField = { name: string; label: string; placeholder?: string };
export type AnswerOption = { value: string; label: string };
export type AnswerForm = {
  kind: string; question: string;
  options?: AnswerOption[]; fields?: AnswerField[];
};

export type Decision = {
  id: string;
  type: string;
  column: string | null;
  role?: string | null;
  state: DecisionState;
  selected: boolean;
  selectable: boolean;
  protected: boolean;
  answered: boolean;
  asked: boolean;
  count: number;
  finding: string;
  proposal: string;
  why: string;
  reason: string | null;
  reversible: boolean;
  fingerprint: string | null;
  examples: { before?: string; after?: string }[];
  answer_form: AnswerForm | null;
};

export type CleaningPlan = {
  decisions: Decision[];
  counts: Partial<Record<DecisionState, number>>;
  summary: string;
  request: string;
  asked_for_nothing: boolean;
  unmatched: string[];
  approvable: number;
  deferred_answers: { id: string; column: string; kind: string; reason: string }[];
  withheld: { column?: string; action?: string; reason?: string; candidates?: number }[];
};

export type PlanResponse = {
  plan: CleaningPlan;
  dataset: PublicDataset | null;
  run: CleaningRunStatus | null;
  review_token: string;
};

export type PlanState = {
  run_id: string; review_token: string;
  choices: { column: string; action: string; fingerprint: string; candidate_cells: number }[];
  expired: boolean; approved_steps: number; approved_cells: number;
  can_rollback: boolean; rolled_back: boolean;
  run: CleaningRunStatus | null;
};

export type ApprovalResult = {
  applied: { id: string; column: string; action: string; cells: number }[];
  failed: { id: string; column: string; reason: string }[];
  refused: { id: string; column?: string; reason: string }[];
  stopped_early: boolean;
  run: CleaningRunStatus | null;
  message: string;
};

// Answers are collected per decision id and posted back so the engine can
// build a rule it is able to check.
export type AnswerMap = Record<string, Record<string, unknown>>;

// ---------------------------------------------------------------------------
// Analysis as a conversation.
// Every number in `answer` was computed by the engine; nothing in the prose
// is written from the question.
export type AnswerChartSpec = {
  type: "bar" | "line";
  title: string;
  x_label: string | null;
  y_label: string;
  points: { x: string; y: number | null }[];
};

export type QuerySpec = {
  operation: string;
  metric: string | null;
  aggregation: string;
  group_by: string | null;
  time_column: string | null;
  granularity: string;
  filters: { column: string; op: string; value: unknown }[];
  limit: number;
  sort: string;
};

export type AnalysisTurn = {
  question: string;
  answer: string;
  caveats: string[];
  chart: AnswerChartSpec | null;
  table: { key: string; value: number | null }[];
  spec: QuerySpec;
  // "model" when a model read the question, "rules" when it was read
  // literally, "previous" when it inherited the question before it.
  planned_by: "model" | "rules" | "previous";
  follow_ups: string[];
  rows_considered: number;
  value: number | null;
  value_label: string | null;
  groups_total: number | null;
  asked_at?: string;
  dataset_name?: string | null;
};

export type AnalysisThread = {
  turns: AnalysisTurn[];
  dataset: { name: string | null; format: string | null; size_kb: number | null } | null;
  model: string;
};

// ---------------------------------------------------------------------------
// Architecture as a dialogue.
export type DesignQuestion = {
  key: string; question: string; why: string; options: string[];
};

export type DesignComponent = {
  step: string; tool: string; does: string; why: string; alternatives: string[];
};

export type CostLine = { item: string; monthly: number; basis: string };

export type DesignCost = {
  lines: CostLine[];
  total_month: number;
  yearly: number;
  assumptions: string[];
  note: string;
  verdict: string | null;
};

export type DesignBrief = {
  sources?: string[]; destinations?: string[]; notes?: string[];
  cloud?: string; freshness?: string; data_gb?: number;
  budget_month?: number; team?: string; row_count?: number;
};

export type DesignProposal = {
  shape: string; shape_name: string; fits: string; idea: string;
  because: string[];
  components: DesignComponent[];
  diagram: string;
  cost: DesignCost;
  still_open: DesignQuestion[];
  readiness: { answered: number; total: number; enough_to_propose: boolean };
  brief: DesignBrief;
};

export type DesignState = {
  brief: DesignBrief;
  questions: DesignQuestion[];
  readiness: { answered: number; total: number; enough_to_propose: boolean };
  proposal: DesignProposal | null;
  turns: { said: string; at: string }[];
};
