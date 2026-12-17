import type { AnalysisDocuments } from "@/lib/api/types";

/** The workflow's progress steps, in order (backend/app/ai/graphs/analysis.py). */
export const ANALYSIS_STEPS = [
  { key: "validating", label: "Checking the documents" },
  { key: "indexing_resume", label: "Indexing your resume" },
  { key: "retrieving_evidence", label: "Finding evidence" },
  { key: "matching_skills", label: "Matching skills" },
  { key: "assessing_profile", label: "Assessing experience, projects and education" },
  { key: "scoring", label: "Calculating the score" },
  { key: "writing_explanations", label: "Writing the explanation" },
  { key: "saving", label: "Saving the results" },
] as const;

/** Index of the current step, or -1 while queued / unknown. */
export function stepIndex(step: string | null | undefined): number {
  return ANALYSIS_STEPS.findIndex((s) => s.key === step);
}

export function analysisTitle(docs: AnalysisDocuments | null | undefined): string {
  if (!docs) return "Analysis";
  const job = docs.job_title
    ? docs.company_name
      ? `${docs.job_title} · ${docs.company_name}`
      : docs.job_title
    : "Deleted job description";
  return job;
}

export function resumeLabel(docs: AnalysisDocuments | null | undefined): string {
  if (!docs?.resume_title) return "Deleted resume";
  return docs.resume_version_number
    ? `${docs.resume_title} (v${docs.resume_version_number})`
    : docs.resume_title;
}

/** A score band word, so the number is never colour-only. */
export function scoreBand(score: number): { label: string; tone: "good" | "warning" | "critical" } {
  if (score >= 75) return { label: "Strong match", tone: "good" };
  if (score >= 50) return { label: "Partial match", tone: "warning" };
  return { label: "Weak match", tone: "critical" };
}

/** Chart colour for each score band. */
export const BAND_COLOR = {
  good: "var(--viz-good)",
  warning: "var(--viz-warning)",
  critical: "var(--viz-critical)",
} as const;

export function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}
