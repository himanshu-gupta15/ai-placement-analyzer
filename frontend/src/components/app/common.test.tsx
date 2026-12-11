import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ConfirmButton, StatusBadge, formatBytes, humanize } from "./common";

describe("StatusBadge", () => {
  it("always shows a word, not only a colour", () => {
    render(<StatusBadge status="failed" />);
    expect(screen.getByText("Failed")).toBeInTheDocument();
  });
});

describe("ConfirmButton", () => {
  it("only runs the action after confirmation", async () => {
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(
      <ConfirmButton title="Delete it?" description="Gone forever." onConfirm={onConfirm}>
        Delete
      </ConfirmButton>,
    );
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.getByRole("alertdialog")).toHaveTextContent("Gone forever.");
    await userEvent.click(screen.getAllByRole("button", { name: "Delete" }).at(-1)!);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
});

describe("formatting", () => {
  it("formats bytes and enum values", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1536)).toBe("2 KB");
    expect(formatBytes(1.5 * 1024 * 1024)).toBe("1.5 MB");
    expect(humanize("missing_required")).toBe("Missing required");
  });
});
