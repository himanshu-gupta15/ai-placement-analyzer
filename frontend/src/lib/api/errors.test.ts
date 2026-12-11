import { describe, expect, it } from "vitest";

import { ApiError } from "./client";
import { errorMessage, fieldErrors } from "./errors";

const err = (code: string, extra: Partial<ConstructorParameters<typeof ApiError>[0]> = {}) =>
  new ApiError({ status: 400, code, message: `server: ${code}`, ...extra });

describe("errorMessage", () => {
  it("explains rate limits with the wait time", () => {
    expect(errorMessage(err("RATE_LIMITED", { retryAfter: 30 }))).toBe("Too many requests. Try again in 30 seconds.");
    expect(errorMessage(err("RATE_LIMITED", { retryAfter: 61 }))).toBe("Too many requests. Try again in 2 minutes.");
    expect(errorMessage(err("RATE_LIMITED"))).toMatch(/wait a moment/);
  });

  it("lists weak-password reasons", () => {
    expect(errorMessage(err("WEAK_PASSWORD", { details: { reasons: ["Too common.", "Too short."] } }))).toBe(
      "Too common. Too short.",
    );
  });

  it("uses friendly copy, then the server message, then the fallback", () => {
    expect(errorMessage(err("INVALID_CREDENTIALS"))).toMatch(/don't match/);
    expect(errorMessage(err("NOT_FOUND"))).toBe("server: NOT_FOUND");
    expect(errorMessage(new Error("boom"), "Fallback")).toBe("Fallback");
  });
});

describe("fieldErrors", () => {
  it("maps validation details by the last path element", () => {
    const error = err("VALIDATION_ERROR", {
      details: { fields: [{ loc: ["body", "new_password"], message: "Too short", type: "x" }] },
    });
    expect(fieldErrors(error)).toEqual({ new_password: "Too short" });
    expect(fieldErrors(err("NOT_FOUND"))).toEqual({});
  });
});
