import { afterEach, describe, expect, it, vi } from "vitest";

import { apiError, header, json, mockFetch } from "@/test/fetch";

import { ApiError, api, buildUrl, filenameFrom, onSessionEnded, readCsrfToken, toApiError } from "./client";

afterEach(() => onSessionEnded(null));

describe("readCsrfToken", () => {
  it("reads the __Secure- cookie and the plain dev cookie", () => {
    expect(readCsrfToken("a=1; __Secure-csrf_token=abc%3D; b=2")).toBe("abc=");
    expect(readCsrfToken("csrf_token=xyz")).toBe("xyz");
    expect(readCsrfToken("other=1")).toBeNull();
  });

  it("does not match cookies that only end with the name", () => {
    expect(readCsrfToken("evil_csrf_token=nope")).toBeNull();
  });
});

describe("buildUrl", () => {
  it("drops empty values and repeats array params", () => {
    expect(buildUrl("/x", { a: 1, b: undefined, c: "", d: null, ids: ["1", "2"] })).toBe(
      "/api/v1/x?a=1&ids=1&ids=2",
    );
  });
});

describe("toApiError", () => {
  it("parses the error envelope and Retry-After", async () => {
    const error = await toApiError(
      json(429, { error: { code: "RATE_LIMITED", message: "slow down", request_id: "r1" } }, { "Retry-After": "120" }),
    );
    expect(error).toMatchObject({ status: 429, code: "RATE_LIMITED", requestId: "r1", retryAfter: 120 });
  });

  it("falls back for non-JSON bodies", async () => {
    const error = await toApiError(new Response("<html>bad gateway</html>", { status: 502 }));
    expect(error.code).toBe("HTTP_502");
    expect(error.message).not.toContain("<html>");
  });
});

describe("filenameFrom", () => {
  it("prefers the RFC 5987 name", () => {
    expect(filenameFrom(`attachment; filename="a.pdf"; filename*=UTF-8''r%C3%A9sum%C3%A9.pdf`, "x")).toBe("résumé.pdf");
    expect(filenameFrom(`attachment; filename="a.pdf"`, "x")).toBe("a.pdf");
    expect(filenameFrom(null, "fallback.pdf")).toBe("fallback.pdf");
  });
});

describe("api", () => {
  it("sends the CSRF header on unsafe methods only", async () => {
    document.cookie = "csrf_token=tok123; path=/";
    const { calls } = mockFetch(() => json(200, { ok: true }));
    await api("/things");
    await api("/things", { method: "POST", json: { a: 1 } });
    expect(header(calls[0].init, "X-CSRF-Token")).toBeUndefined();
    expect(header(calls[1].init, "X-CSRF-Token")).toBe("tok123");
    expect(calls[1].init.credentials).toBe("include");
    expect(calls[1].init.body).toBe(JSON.stringify({ a: 1 }));
  });

  it("returns undefined for 204", async () => {
    mockFetch(() => new Response(null, { status: 204 }));
    await expect(api("/things", { method: "DELETE" })).resolves.toBeUndefined();
  });

  it("refreshes once for concurrent expired-token responses, then retries each", async () => {
    let refreshed = false;
    const { calls } = mockFetch((url) => {
      if (url.endsWith("/auth/refresh")) {
        refreshed = true;
        return json(200, {});
      }
      return refreshed ? json(200, { url }) : apiError(401, "ACCESS_TOKEN_EXPIRED");
    });
    const results = await Promise.all([api<{ url: string }>("/a"), api<{ url: string }>("/b")]);
    expect(results.map((r) => r.url)).toEqual(["/api/v1/a", "/api/v1/b"]);
    expect(calls.filter((c) => c.url.endsWith("/auth/refresh"))).toHaveLength(1);
  });

  it("treats a TOKEN_ROTATED refresh as success", async () => {
    let refreshed = false;
    mockFetch((url) => {
      if (url.endsWith("/auth/refresh")) {
        refreshed = true;
        return apiError(401, "TOKEN_ROTATED");
      }
      return refreshed ? json(200, { ok: 1 }) : apiError(401, "ACCESS_TOKEN_EXPIRED");
    });
    await expect(api("/a")).resolves.toEqual({ ok: 1 });
  });

  it("ends the session when the refresh fails, and does not loop", async () => {
    const ended = vi.fn();
    onSessionEnded(ended);
    const { calls } = mockFetch((url) =>
      url.endsWith("/auth/refresh") ? apiError(401, "SESSION_EXPIRED") : apiError(401, "ACCESS_TOKEN_EXPIRED"),
    );
    await expect(api("/a")).rejects.toMatchObject({ code: "SESSION_EXPIRED" });
    expect(ended).toHaveBeenCalledWith("SESSION_EXPIRED");
    expect(calls).toHaveLength(2);
  });

  it("reports a revoked session without refreshing", async () => {
    const ended = vi.fn();
    onSessionEnded(ended);
    const { calls } = mockFetch(() => apiError(401, "SESSION_REVOKED"));
    await expect(api("/a")).rejects.toBeInstanceOf(ApiError);
    expect(ended).toHaveBeenCalledWith("SESSION_REVOKED");
    expect(calls).toHaveLength(1);
  });

  it("does not end the session for ordinary errors", async () => {
    const ended = vi.fn();
    onSessionEnded(ended);
    mockFetch(() => apiError(404, "NOT_FOUND", "Analysis not found."));
    await expect(api("/a")).rejects.toMatchObject({ status: 404, message: "Analysis not found." });
    expect(ended).not.toHaveBeenCalled();
  });

  it("turns network failures into NETWORK_ERROR", async () => {
    mockFetch(() => {
      throw new TypeError("Failed to fetch");
    });
    await expect(api("/a")).rejects.toMatchObject({ status: 0, code: "NETWORK_ERROR" });
  });

  it("times out slow requests", async () => {
    mockFetch(
      (_url, init) =>
        new Promise((_, reject) => {
          init.signal?.addEventListener("abort", () => reject(init.signal?.reason));
        }),
    );
    await expect(api("/a", { timeoutMs: 10 })).rejects.toMatchObject({ code: "TIMEOUT" });
  });
});
