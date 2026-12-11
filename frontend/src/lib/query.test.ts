import { describe, expect, it } from "vitest";

import { ApiError } from "./api/client";
import { shouldRetry } from "./query";

describe("shouldRetry", () => {
  it("never retries client errors and retries others twice", () => {
    const notFound = new ApiError({ status: 404, code: "NOT_FOUND", message: "" });
    const down = new ApiError({ status: 503, code: "UNAVAILABLE", message: "" });
    expect(shouldRetry(0, notFound)).toBe(false);
    expect(shouldRetry(0, down)).toBe(true);
    expect(shouldRetry(1, down)).toBe(true);
    expect(shouldRetry(2, down)).toBe(false);
  });
});
