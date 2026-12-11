import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Dropzone, MAX_UPLOAD_BYTES, checkFile } from "./dropzone";

const file = (name: string, size: number) => new File([new Uint8Array(size)], name);

describe("checkFile", () => {
  it("accepts PDF and DOCX within the limit", () => {
    expect(checkFile(file("cv.PDF", 10))).toBeNull();
    expect(checkFile(file("cv.docx", 10))).toBeNull();
  });
  it("rejects other types, empty and oversized files", () => {
    expect(checkFile(file("cv.exe", 10))).toMatch(/PDF or Word/);
    expect(checkFile(file("cv.pdf.exe", 10))).toMatch(/PDF or Word/);
    expect(checkFile(file("cv.pdf", 0))).toMatch(/empty/);
    expect(checkFile(file("cv.pdf", MAX_UPLOAD_BYTES + 1))).toMatch(/larger than 10 MB/);
  });
});

describe("Dropzone", () => {
  it("is keyboard reachable through a labelled file input", async () => {
    const onFile = vi.fn();
    render(<Dropzone onFile={onFile} />);
    const input = screen.getByLabelText(/drop a pdf or docx/i);
    await userEvent.upload(input, file("cv.pdf", 5));
    expect(onFile).toHaveBeenCalledWith(expect.objectContaining({ name: "cv.pdf" }));
  });

  it("accepts a dropped file", () => {
    const onFile = vi.fn();
    const { container } = render(<Dropzone onFile={onFile} />);
    const zone = container.firstElementChild as HTMLElement;
    fireEvent.drop(zone, { dataTransfer: { files: [file("cv.docx", 5)] } });
    expect(onFile).toHaveBeenCalledTimes(1);
  });
});
