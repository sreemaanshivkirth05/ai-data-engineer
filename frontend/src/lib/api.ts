import type {
  AnalysisReport, AnalysisThread, AnalysisTurn, ApprovalResult, ArchitectResult, CleanResult, CleaningRunStatus, JobsResponse,
  DesignState, PlanResponse, PlanState, PublicDataset, ReportsResponse, ReviewData, StudioOverview
} from "./types";

export class ApiError extends Error {
  status: number;
  data: unknown;
  constructor(message: string, status: number, data?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.data = data;
  }
}

async function request<T>(url: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, { credentials: "same-origin", cache: "no-store", ...init });
  } catch (cause) {
    if ((cause as Error)?.name === "AbortError") throw cause;
    throw new ApiError("Cannot reach the Studio server. Check that the backend is running.", 0);
  }
  const text = await response.text();
  let data: unknown = null;
  if (text) {
    try { data = JSON.parse(text); } catch { data = text; }
  }
  if (!response.ok) {
    // A session that has expired, or an account that was signed out
    // elsewhere, answers 401 with somewhere to go. Carry the current page so
    // signing in comes back here rather than to the overview.
    if (response.status === 401 && data && typeof data === "object" && "login_url" in data) {
      const next = encodeURIComponent(window.location.pathname + window.location.search);
      window.location.assign(`${String((data as { login_url: unknown }).login_url)}?next=${next}`);
    }
    let message = `Request failed with status ${response.status}`;
    if (data && typeof data === "object" && "error" in data) message = String((data as { error: unknown }).error);
    else if (typeof data === "string" && data.trim()) message = data.slice(0, 300);
    throw new ApiError(message, response.status, data);
  }
  return data as T;
}

const post = <T,>(url: string, body?: FormData, signal?: AbortSignal) =>
  request<T>(url, { method: "POST", body, signal });

export const api = {
  overview: (signal?: AbortSignal) => request<StudioOverview>("/api/studio/overview", { signal }),
  reports: () => request<ReportsResponse>("/api/studio/reports"),
  clearDataset: () => post<{ status: string }>("/api/studio/clear-dataset"),
  uploadDataset: (file: File) => {
    const form = new FormData();
    form.set("file", file);
    return post<{ dataset: PublicDataset }>("/api/studio/dataset", form);
  },
  clean: (form: FormData, signal?: AbortSignal) => post<CleanResult>("/api/studio/clean", form, signal),

  // The plain-English flow: describe, then approve what you agree with.
  plan: (form: FormData, signal?: AbortSignal) =>
    post<PlanResponse>("/api/studio/plan", form, signal),
  planState: (signal?: AbortSignal) => request<PlanState>("/api/studio/plan", { signal }),
  approvePlan: (ids: string[]) => {
    const form = new FormData();
    form.set("decisions", JSON.stringify(ids));
    form.set("confirm", "yes");
    return post<ApprovalResult>("/api/studio/plan/approve", form);
  },
  undoPlan: () => {
    const form = new FormData();
    form.set("confirm", "yes");
    return post<{ run: CleaningRunStatus; message: string }>("/api/studio/plan/undo", form);
  },

  review: () => request<ReviewData>("/api/studio/clean/review"),
  applyReview: (form: FormData) =>
    post<{ run: CleaningRunStatus }>("/api/studio/clean/review/apply", form),
  rollbackReview: (form: FormData) =>
    post<{ run: CleaningRunStatus }>("/api/studio/clean/review/rollback", form),
  jobs: (signal?: AbortSignal) => request<JobsResponse>("/api/studio/jobs", { signal }),
  enqueueJob: (form: FormData) => post<{ job_id: string }>("/api/studio/jobs", form),
  cancelJob: (id: string) => {
    const form = new FormData();
    form.set("confirm", "yes");
    return post<{ status: string }>(`/api/studio/jobs/${encodeURIComponent(id)}/cancel`, form);
  },
  approveJob: (id: string, form: FormData) =>
    post<{ status: string }>(`/api/studio/jobs/${encodeURIComponent(id)}/approve`, form),
  analyze: (form: FormData, signal?: AbortSignal) => post<AnalysisReport>("/analyze", form, signal),

  // Analysis as a conversation: one thread per account.
  analysisThread: (signal?: AbortSignal) =>
    request<AnalysisThread>("/api/studio/analysis", { signal }),
  ask: (question: string, signal?: AbortSignal) => {
    const form = new FormData();
    form.set("question", question);
    return post<{ turn: AnalysisTurn; turns: AnalysisTurn[] }>("/api/studio/analysis", form, signal);
  },
  resetThread: () => post<{ turns: AnalysisTurn[] }>("/api/studio/analysis/reset"),
  design: (form: FormData, signal?: AbortSignal) => post<ArchitectResult>("/api/studio/design", form, signal),

  // Architecture as a dialogue: describe, answer, propose, revise.
  designState: (signal?: AbortSignal) => request<DesignState>("/api/studio/design", { signal }),
  describeDesign: (text: string) => {
    const form = new FormData();
    form.set("text", text);
    return post<DesignState>("/api/studio/design/describe", form);
  },
  answerDesign: (key: string, value: string) => {
    const form = new FormData();
    form.set("key", key);
    form.set("value", value);
    return post<DesignState>("/api/studio/design/answer", form);
  },
  resetDesign: () => post<DesignState>("/api/studio/design/reset")
};
