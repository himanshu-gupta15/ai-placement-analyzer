"use client";

import type { ComponentProps } from "react";
import type { FieldError as RHFError } from "react-hook-form";

import { Field, FieldDescription, FieldError, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";

/** Label + input + description + error, wired for screen readers. */
export function TextField({
  id,
  label,
  error,
  description,
  ...props
}: ComponentProps<typeof Input> & {
  id: string;
  label: string;
  error?: RHFError | { message?: string };
  description?: string;
}) {
  const describedBy = [description ? `${id}-desc` : null, error ? `${id}-error` : null]
    .filter(Boolean)
    .join(" ");
  return (
    <Field data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      <Input
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy || undefined}
        {...props}
      />
      {description ? <FieldDescription id={`${id}-desc`}>{description}</FieldDescription> : null}
      {error?.message ? <FieldError id={`${id}-error`}>{error.message}</FieldError> : null}
    </Field>
  );
}
