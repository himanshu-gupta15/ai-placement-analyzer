import { describe, expect, it } from "vitest";

import { changePasswordSchema, registerSchema, safeNext } from "./validation";

describe("safeNext", () => {
  it("allows only same-site relative paths", () => {
    expect(safeNext("/analyses/1?x=1")).toBe("/analyses/1?x=1");
    for (const bad of ["https://evil.test", "//evil.test", "/\\evil.test", "javascript:alert(1)", "", null]) {
      expect(safeNext(bad)).toBe("/dashboard");
    }
  });
});

describe("password rules", () => {
  it("requires matching passwords of at least 10 characters", () => {
    const base = { full_name: "Ada", email: "ada@example.com" };
    expect(registerSchema.safeParse({ ...base, password: "short", confirm: "short" }).success).toBe(false);
    expect(registerSchema.safeParse({ ...base, password: "long enough 1", confirm: "different 12" }).success).toBe(false);
    expect(registerSchema.safeParse({ ...base, password: "long enough 1", confirm: "long enough 1" }).success).toBe(true);
    expect(changePasswordSchema.safeParse({ current: "", password: "long enough 1", confirm: "long enough 1" }).success).toBe(false);
  });
});
