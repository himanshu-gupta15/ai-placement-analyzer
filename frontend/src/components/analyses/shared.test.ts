import { describe, expect, it } from "vitest";

import { safeHref } from "./skill-gaps";
import { analysisTitle, resumeLabel, scoreBand, stepIndex } from "./shared";

describe("analysis helpers", () => {
  it("labels score bands with words", () => {
    expect(scoreBand(80)).toEqual({ label: "Strong match", tone: "good" });
    expect(scoreBand(50).tone).toBe("warning");
    expect(scoreBand(49.9).tone).toBe("critical");
  });

  it("orders progress steps", () => {
    expect(stepIndex("validating")).toBe(0);
    expect(stepIndex("saving")).toBe(7);
    expect(stepIndex(null)).toBe(-1);
  });

  it("names deleted documents honestly", () => {
    const docs = { resume_title: null, resume_version_number: null, job_title: null, company_name: null };
    expect(analysisTitle(docs)).toBe("Deleted job description");
    expect(resumeLabel(docs)).toBe("Deleted resume");
    expect(analysisTitle({ ...docs, job_title: "SWE", company_name: "Acme" })).toBe("SWE · Acme");
  });
});

describe("safeHref", () => {
  it("only allows http(s) links", () => {
    expect(safeHref("https://docs.python.org/3/")).toBe("https://docs.python.org/3/");
    expect(safeHref("javascript:alert(1)")).toBeNull();
    expect(safeHref("data:text/html,x")).toBeNull();
    expect(safeHref("not a url")).toBeNull();
    expect(safeHref(null)).toBeNull();
  });
});
