import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

export const useOverview = () =>
  useQuery({ queryKey: ["overview"], queryFn: ({ signal }) => api.overview(signal), staleTime: 5_000 });
export const useReports = () =>
  useQuery({ queryKey: ["reports"], queryFn: () => api.reports(), staleTime: 5_000 });

/** Polls only while a queued job is still moving, so an idle queue makes no requests. */
export const useJobs = () =>
  useQuery({
    queryKey: ["jobs"],
    queryFn: ({ signal }) => api.jobs(signal),
    staleTime: 2_000,
    refetchInterval: query => {
      const jobs = query.state.data?.jobs ?? [];
      return jobs.some(job => job.state === "queued" || job.state === "running") ? 4_000 : false;
    }
  });
