/**
 * The only way the frontend talks to the backend.
 *
 * - Same-origin `/api/v1/*` (Next.js rewrites it to FastAPI), cookies included.
 * - CSRF: the `csrf_token` cookie is echoed as `X-CSRF-Token` on unsafe methods.
 *   It changes after login/refresh, so it is read from the cookie every time.
 * - 401 ACCESS_TOKEN_EXPIRED -> one shared (single-flight) refresh, then one retry.
 *   401 TOKEN_ROTATED -> another tab refreshed: retry once.
 *   Session-over codes -> `onSessionEnded` (the app redirects to /login).
 * - Timeouts via AbortController; network failures become ApiError("NETWORK_ERROR").
 */

export const API_BASE = "/api/v1";

const SESSION_OVER = new Set([
  "SESSION_EXPIRED",
  "SESSION_REVOKED",
  "REFRESH_TOKEN_REUSED",
  "INVALID_TOKEN",
  "NOT_AUTHENTICATED",
]);
const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown> | null;
  readonly requestId: string | null;
  readonly retryAfter: number | null;

  constructor(init: {
    status: number;
    code: string;
    message: string;
    details?: Record<string, unknown> | null;
    requestId?: string | null;
    retryAfter?: number | null;
  }) {
    super(init.message);
    this.name = "ApiError";
    this.status = init.status;
    this.code = init.code;
    this.details = init.details ?? null;
    this.requestId = init.requestId ?? null;
    this.retryAfter = init.retryAfter ?? null;
  }
}

export function isApiError(error: unknown, code?: string): error is ApiError {
  return error instanceof ApiError && (code === undefined || error.code === code);
}

// ------------------------------------------------------------------ session hooks

type SessionEndedHandler = (code: string) => void;
let sessionEndedHandler: SessionEndedHandler | null = null;

/** Registered once by the app shell; called when the server says the session is over. */
export function onSessionEnded(handler: SessionEndedHandler | null): void {
  sessionEndedHandler = handler;
}

export function readCsrfToken(cookieString?: string): string | null {
  const source = cookieString ?? (typeof document === "undefined" ? "" : document.cookie);
  for (const part of source.split(";")) {
    const [rawName, ...rest] = part.trim().split("=");
    if (rawName === "__Secure-csrf_token" || rawName === "csrf_token") {
      return decodeURIComponent(rest.join("="));
    }
  }
  return null;
}

let refreshInFlight: Promise<boolean> | null = null;

/** Single-flight: concurrent 401s share one refresh request. */
export function refreshSession(): Promise<boolean> {
  refreshInFlight ??= (async () => {
    try {
      const response = await fetch(`${API_BASE}/auth/refresh`, {
        method: "POST",
        credentials: "include",
        headers: { Accept: "application/json" },
      });
      if (response.ok) return true;
      // Another tab rotated the token a moment ago: our cookies are already fresh.
      const body = await safeJson(response);
      return errorCode(body) === "TOKEN_ROTATED";
    } catch {
      return false;
    } finally {
      // Concurrent callers already hold this promise; a later expiry must start a new
      // refresh instead of reusing this (possibly stale) result.
      refreshInFlight = null;
    }
  })();
  return refreshInFlight;
}

// ------------------------------------------------------------------ helpers

async function safeJson(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

function errorCode(body: unknown): string | null {
  if (body && typeof body === "object" && "error" in body) {
    const error = (body as { error?: { code?: unknown } }).error;
    if (error && typeof error.code === "string") return error.code;
  }
  return null;
}

export async function toApiError(response: Response): Promise<ApiError> {
  const body = await safeJson(response);
  const error =
    body && typeof body === "object" && "error" in body
      ? ((body as { error: Record<string, unknown> }).error ?? {})
      : {};
  const retry = response.headers.get("Retry-After");
  return new ApiError({
    status: response.status,
    code: typeof error.code === "string" ? error.code : `HTTP_${response.status}`,
    message:
      typeof error.message === "string"
        ? error.message
        : "Something went wrong. Please try again.",
    details: (error.details as Record<string, unknown> | undefined) ?? null,
    requestId: typeof error.request_id === "string" ? error.request_id : null,
    retryAfter: retry && /^\d+$/.test(retry) ? Number(retry) : null,
  });
}

export type Query = Record<string, string | number | boolean | null | undefined | string[]>;

export function buildUrl(path: string, query?: Query): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) value.forEach((v) => params.append(key, v));
    else params.append(key, String(value));
  }
  const qs = params.toString();
  return `${API_BASE}${path}${qs ? `?${qs}` : ""}`;
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  query?: Query;
  json?: unknown;
  form?: FormData;
  headers?: Record<string, string>;
  signal?: AbortSignal;
  /** Milliseconds; LLM-backed calls pass a longer value. */
  timeoutMs?: number;
  /** Internal: retries already used. */
  _attempt?: number;
}

const DEFAULT_TIMEOUT_MS = 30_000;

async function send(path: string, options: RequestOptions): Promise<Response> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json", ...options.headers };
  let body: BodyInit | undefined;
  if (options.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.json);
  } else if (options.form) {
    body = options.form; // the browser sets the multipart boundary
  }
  if (UNSAFE.has(method)) {
    const csrf = readCsrfToken();
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }
  const controller = new AbortController();
  const timeout = setTimeout(
    () => controller.abort(new DOMException("timeout", "TimeoutError")),
    options.timeoutMs ?? DEFAULT_TIMEOUT_MS,
  );
  const onAbort = () => controller.abort(options.signal?.reason);
  options.signal?.addEventListener("abort", onAbort, { once: true });
  try {
    return await fetch(buildUrl(path, options.query), {
      method,
      headers,
      body,
      credentials: "include",
      signal: controller.signal,
    });
  } catch (error) {
    if (options.signal?.aborted) throw error; // the caller cancelled: let React Query handle it
    const timedOut = error instanceof DOMException && error.name === "TimeoutError";
    throw new ApiError({
      status: 0,
      code: timedOut ? "TIMEOUT" : "NETWORK_ERROR",
      message: timedOut
        ? "The server took too long to respond. Please try again."
        : "Can't reach the server. Check your connection and try again.",
    });
  } finally {
    clearTimeout(timeout);
    options.signal?.removeEventListener("abort", onAbort);
  }
}

/** Raw response with auth recovery applied; throws ApiError for non-2xx. */
export async function request(path: string, options: RequestOptions = {}): Promise<Response> {
  const response = await send(path, options);
  if (response.ok) return response;
  const error = await toApiError(response);
  const attempt = options._attempt ?? 0;
  if (response.status === 401 && attempt === 0) {
    if (error.code === "TOKEN_ROTATED") {
      return request(path, { ...options, _attempt: 1 });
    }
    if (error.code === "ACCESS_TOKEN_EXPIRED") {
      if (await refreshSession()) return request(path, { ...options, _attempt: 1 });
      sessionEndedHandler?.("SESSION_EXPIRED");
      throw new ApiError({
        status: 401,
        code: "SESSION_EXPIRED",
        message: "Your session has ended. Please log in again.",
      });
    }
  }
  if (response.status === 401 && SESSION_OVER.has(error.code)) {
    sessionEndedHandler?.(error.code);
  }
  throw error;
}

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const response = await request(path, options);
  if (response.status === 204) return undefined as T;
  return (await safeJson(response)) as T;
}

// ------------------------------------------------------------------ downloads

export function filenameFrom(disposition: string | null, fallback: string): string {
  if (!disposition) return fallback;
  const star = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  if (star) {
    try {
      return decodeURIComponent(star[1]);
    } catch {
      /* fall through */
    }
  }
  const plain = /filename="([^"]+)"/i.exec(disposition);
  return plain ? plain[1] : fallback;
}

/** Fetch an authenticated file and save it (never rendered inline). */
export async function download(path: string, fallbackName: string, query?: Query): Promise<void> {
  const response = await request(path, { query, timeoutMs: 120_000 });
  const blob = await response.blob();
  const name = filenameFrom(response.headers.get("Content-Disposition"), fallbackName);
  const url = URL.createObjectURL(blob);
  try {
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = name;
    anchor.rel = "noopener";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  }
}

// ------------------------------------------------------------------ uploads

/**
 * Multipart upload with progress (fetch cannot report upload progress).
 * Applies the same CSRF and refresh rules as `request`.
 */
export function upload<T>(
  path: string,
  form: FormData,
  onProgress?: (fraction: number) => void,
  attempt = 0,
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}${path}`);
    xhr.withCredentials = true;
    xhr.setRequestHeader("Accept", "application/json");
    const csrf = readCsrfToken();
    if (csrf) xhr.setRequestHeader("X-CSRF-Token", csrf);
    xhr.timeout = 300_000;
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress?.(event.loaded / event.total);
    };
    xhr.onerror = () =>
      reject(
        new ApiError({
          status: 0,
          code: "NETWORK_ERROR",
          message: "The upload failed. Check your connection and try again.",
        }),
      );
    xhr.ontimeout = () =>
      reject(new ApiError({ status: 0, code: "TIMEOUT", message: "The upload timed out." }));
    xhr.onload = async () => {
      const response = new Response(xhr.responseText || null, {
        status: xhr.status,
        headers: { "Retry-After": xhr.getResponseHeader("Retry-After") ?? "" },
      });
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve((await safeJson(response)) as T);
        return;
      }
      const error = await toApiError(response);
      if (xhr.status === 401 && attempt === 0) {
        const retry =
          error.code === "TOKEN_ROTATED" ||
          (error.code === "ACCESS_TOKEN_EXPIRED" && (await refreshSession()));
        if (retry) {
          upload<T>(path, form, onProgress, 1).then(resolve, reject);
          return;
        }
        if (error.code === "ACCESS_TOKEN_EXPIRED") sessionEndedHandler?.("SESSION_EXPIRED");
      }
      if (xhr.status === 401 && SESSION_OVER.has(error.code)) sessionEndedHandler?.(error.code);
      reject(error);
    };
    xhr.send(form);
  });
}
