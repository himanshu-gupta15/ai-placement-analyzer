"use client";

import { UploadCloud } from "lucide-react";
import { useId, useRef, useState, type DragEvent } from "react";

import { cn } from "@/lib/utils";

export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
const ACCEPT = {
  ".pdf": "application/pdf",
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
};

/** Client-side pre-check only; the server validates content (magic bytes, structure). */
export function checkFile(file: File, maxBytes = MAX_UPLOAD_BYTES): string | null {
  const name = file.name.toLowerCase();
  if (!Object.keys(ACCEPT).some((ext) => name.endsWith(ext))) {
    return "Choose a PDF or Word (.docx) file.";
  }
  if (file.size === 0) return "This file is empty.";
  if (file.size > maxBytes) {
    return `This file is larger than ${Math.round(maxBytes / (1024 * 1024))} MB.`;
  }
  return null;
}

export function Dropzone({
  onFile,
  disabled,
  label = "Drop a PDF or DOCX here, or browse",
  hint = "Up to 10 MB. Text-based PDFs work best; scanned images can't be read.",
}: {
  onFile: (file: File) => void;
  disabled?: boolean;
  label?: string;
  hint?: string;
}) {
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);

  const take = (files: FileList | null) => {
    const file = files?.[0];
    if (file) onFile(file);
  };

  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    setDragging(false);
    if (!disabled) take(event.dataTransfer.files);
  };

  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        if (!disabled) setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={onDrop}
      className={cn(
        "flex flex-col items-center justify-center rounded-xl border-2 border-dashed bg-card px-6 py-10 text-center transition-colors",
        dragging ? "border-brand bg-brand/5" : "border-border",
        disabled && "opacity-60",
      )}
    >
      <UploadCloud className="mb-3 size-8 text-muted-foreground" aria-hidden />
      <label htmlFor={inputId} className="cursor-pointer text-sm font-medium">
        {label.split("browse")[0]}
        <span className="text-brand underline-offset-4 hover:underline">browse</span>
      </label>
      <p className="mt-1 text-xs text-muted-foreground">{hint}</p>
      <input
        ref={inputRef}
        id={inputId}
        type="file"
        className="sr-only"
        accept={Object.entries(ACCEPT).flat().join(",")}
        disabled={disabled}
        onChange={(e) => {
          take(e.target.files);
          e.target.value = "";
        }}
      />
    </div>
  );
}
