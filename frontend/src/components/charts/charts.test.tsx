import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { BandBadge } from "@/components/analyses/band-badge";

import { ScoreMeters } from "./charts";
import { ScoreRing } from "./score-ring";

describe("ScoreMeters", () => {
  it("writes out every value, and says when a part was not assessed", () => {
    render(
      <ScoreMeters
        data={[
          { key: "a", label: "Projects", weight: "17%", value: 0, color: "red" },
          { key: "b", label: "Education", weight: "0%", value: null, color: "red", note: "No requirement stated." },
        ]}
      />,
    );
    const [projects, education] = screen.getAllByRole("listitem");
    expect(projects).toHaveTextContent("Projects · 17%0");
    expect(projects).not.toHaveTextContent("Not assessed");
    expect(education).toHaveTextContent("Not assessed");
    expect(education).toHaveTextContent("No requirement stated.");
  });
});

describe("ScoreRing and BandBadge", () => {
  it("shows the score and its band as text, not only as colour", () => {
    render(
      <>
        <ScoreRing score={67.6} color="green" />
        <BandBadge score={67.6} />
      </>,
    );
    expect(screen.getByText("68")).toBeInTheDocument();
    expect(screen.getByText("of 100")).toBeInTheDocument();
    expect(screen.getByText("Partial match")).toBeInTheDocument();
  });
});
