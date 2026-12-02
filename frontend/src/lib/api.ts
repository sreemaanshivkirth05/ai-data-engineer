import type {
  AnalysisReport, ArchitectResult, CleanResult, CleaningRunStatus, JobsResponse, PublicDataset,
  ReportsResponse, ReviewData, StudioOverview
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
  design: (form: FormData, signal?: AbortSignal) => post<ArchitectResult>("/api/studio/design", form, signal)
};
