import { QueryClient } from "@tanstack/react-query";

import { ApiError } from "@/lib/api/client";

/** Retry network/5xx failures twice; never retry 4xx (they won't change). */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
  return failureCount < 2;
}

export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { staleTime: 30_000, retry: shouldRetry, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  });
}

export const keys = {
  me: ["me"] as const,
  sessions: ["me", "sessions"] as const,
  dashboard: ["dashboard"] as const,
  resumes: (page = 1) => ["resumes", page] as const,
  resume: (id: string) => ["resume", id] as const,
  resumeVersion: (id: string, v: string) => ["resume", id, "version", v] as const,
  jobs: (q = "", page = 1) => ["jobs", q, page] as const,
  job: (id: string) => ["job", id] as const,
  analyses: (params: object) => ["analyses", params] as const,
  analysis: (id: string) => ["analysis", id] as const,
  skillGaps: (id: string) => ["analysis", id, "skill-gaps"] as const,
  compare: (ids: string[]) => ["analyses", "compare", ...ids] as const,
  roadmaps: (page = 1) => ["roadmaps", page] as const,
  roadmap: (id: string) => ["roadmap", id] as const,
  categories: ["interviews", "categories"] as const,
  questions: (params: object) => ["interviews", "questions", params] as const,
  sessionsList: (params: object) => ["interviews", "sessions", params] as const,
  session: (id: string) => ["interviews", "session", id] as const,
  analytics: ["interviews", "analytics"] as const,
};
