import { describe, expect, it } from "vitest";

import type { JobRequirementResponse } from "@/lib/api/types";

import { toDrafts, validateDrafts } from "./job-detail";

const req = (id: string, order: number, text = "Python"): JobRequirementResponse => ({
  id,
  category: "required_skill",
  text,
  normalized_skill: "python",
  min_years: null,
  source: "extracted",
  provenance: null,
  evidence: null,
  order_index: order,
});

describe("requirements editor helpers", () => {
  it("keeps the server order", () => {
    expect(toDrafts([req("b", 2), req("a", 1)]).map((d) => d.id)).toEqual(["a", "b"]);
  });

  it("mirrors the API limits", () => {
    const ok = toDrafts([req("a", 1)]);
    expect(validateDrafts(ok)).toBeNull();
    expect(validateDrafts([{ ...ok[0], text: "   " }])).toMatch(/empty/);
    expect(validateDrafts([{ ...ok[0], text: "x".repeat(1001) }])).toMatch(/1,000/);
    expect(validateDrafts([{ ...ok[0], min_years: 51 }])).toMatch(/0 and 50/);
  });
});
