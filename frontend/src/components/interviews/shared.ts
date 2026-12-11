/** Rubric criteria (backend/app/ai/interview/types.py), each scored 0-10. */
export const CRITERIA = [
  { key: "technical_correctness", label: "Technical correctness" },
  { key: "problem_solving", label: "Problem solving" },
  { key: "communication", label: "Communication" },
  { key: "completeness", label: "Completeness" },
  { key: "relevance", label: "Relevance" },
  { key: "practical_understanding", label: "Practical understanding" },
] as const;

export const SCORE_MAX = 10;

/** Mirrors the backend default INTERVIEW_ANSWER_MAX_CHARS; the API is the authority. */
export const ANSWER_MAX_CHARS = 8000;

export function criterionLabel(key: string): string {
  return CRITERIA.find((c) => c.key === key)?.label ?? key.replace(/_/g, " ");
}

export function criteriaBars(values: Record<string, number | null | undefined>) {
  return CRITERIA.map((c) => ({ label: c.label, value: values[c.key] ?? null }));
}
