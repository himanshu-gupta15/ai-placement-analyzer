/**
 * `score_breakdown` is stored as JSON by the scoring engine (docs/SCORING.md).
 * These types describe the fields the UI reads; every read is defensive.
 */

export interface ScoreComponent {
  key: string;
  label: string;
  score: number | null; // 0..1 when evaluable
  weight: number;
  effective_weight: number;
  evaluable: boolean;
  note: string | null;
  details?: Record<string, unknown>;
}

export interface NarrativePoint {
  point: string;
  evidence_quote?: string | null;
  related_skill?: string | null;
}

export interface ScoreBreakdown {
  components: ScoreComponent[];
  weights: Record<string, number>;
  narrative?: {
    source?: string;
    model?: string | null;
    summary?: string;
    strengths?: NarrativePoint[];
    improvements?: NarrativePoint[];
  };
  ats_checks?: { key: string; tip: string; passed: boolean }[];
  confidence_reasons: string[];
  disclaimer?: string;
}

export function readBreakdown(raw: unknown): ScoreBreakdown {
  const value = (raw && typeof raw === "object" ? raw : {}) as Partial<ScoreBreakdown>;
  return {
    components: Array.isArray(value.components) ? value.components : [],
    weights: value.weights ?? {},
    narrative: value.narrative,
    ats_checks: Array.isArray(value.ats_checks) ? value.ats_checks : [],
    confidence_reasons: Array.isArray(value.confidence_reasons)
      ? value.confidence_reasons.filter((r): r is string => typeof r === "string")
      : [],
    disclaimer: value.disclaimer,
  };
}
