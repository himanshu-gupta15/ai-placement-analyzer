import { ApiError } from "./client";

/** Friendly copy for codes where the server message isn't the best UI text. */
const MESSAGES: Record<string, string> = {
  NETWORK_ERROR: "Can't reach the server. Check your connection and try again.",
  TIMEOUT: "The server took too long to respond. Please try again.",
  CSRF_FAILED: "Your session token is out of date. Reload the page and try again.",
  EMAIL_NOT_VERIFIED: "Verify your email address to use this feature.",
  INVALID_CREDENTIALS: "That email and password don't match an account.",
};

export function errorMessage(error: unknown, fallback = "Something went wrong."): string {
  if (error instanceof ApiError) {
    if (error.code === "RATE_LIMITED") {
      return error.retryAfter
        ? `Too many requests. Try again in ${formatWait(error.retryAfter)}.`
        : "Too many requests. Please wait a moment.";
    }
    if (error.code === "WEAK_PASSWORD") {
      const reasons = error.details?.reasons;
      if (Array.isArray(reasons) && reasons.length) return reasons.join(" ");
    }
    return MESSAGES[error.code] ?? error.message ?? fallback;
  }
  return fallback;
}

function formatWait(seconds: number): string {
  if (seconds < 60) return `${seconds} seconds`;
  const minutes = Math.ceil(seconds / 60);
  return `${minutes} minute${minutes === 1 ? "" : "s"}`;
}

/** Field errors from a 422 VALIDATION_ERROR, keyed by the last path element. */
export function fieldErrors(error: unknown): Record<string, string> {
  if (!(error instanceof ApiError) || error.code !== "VALIDATION_ERROR") return {};
  const fields = error.details?.fields;
  const out: Record<string, string> = {};
  if (Array.isArray(fields)) {
    for (const item of fields as { loc?: unknown[]; message?: string }[]) {
      const key = item.loc?.[item.loc.length - 1];
      if (typeof key === "string" && item.message) out[key] = item.message;
    }
  }
  return out;
}
