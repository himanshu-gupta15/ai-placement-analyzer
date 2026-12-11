"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import type { z } from "zod";

import { TextField } from "@/components/app/form-field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { auth } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import { resetSchema } from "@/lib/validation";

export function ResetPasswordForm() {
  const token = useSearchParams().get("token");
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const form = useForm<z.infer<typeof resetSchema>>({
    resolver: zodResolver(resetSchema),
    defaultValues: { password: "", confirm: "" },
  });
  const onSubmit = form.handleSubmit(async (values) => {
    if (!token) return;
    setError(null);
    try {
      setDone((await auth.resetPassword(token, values.password)).message);
    } catch (err) {
      setError(errorMessage(err));
    }
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">Choose a new password</CardTitle>
        <CardDescription>Every device will be signed out once it&apos;s changed.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {!token ? (
          <Alert variant="destructive">
            <AlertDescription>
              This page needs the link from your email.{" "}
              <Link href="/forgot-password" className="underline">
                Request a new one
              </Link>
              .
            </AlertDescription>
          </Alert>
        ) : done ? (
          <>
            <Alert role="status">
              <AlertDescription>{done}</AlertDescription>
            </Alert>
            <Button asChild className="w-full">
              <Link href="/login">Log in</Link>
            </Button>
          </>
        ) : (
          <form onSubmit={onSubmit} noValidate className="space-y-4">
            {error ? (
              <Alert variant="destructive" role="alert">
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            ) : null}
            <TextField
              id="password"
              label="New password"
              type="password"
              autoComplete="new-password"
              error={form.formState.errors.password}
              {...form.register("password")}
            />
            <TextField
              id="confirm"
              label="Confirm new password"
              type="password"
              autoComplete="new-password"
              error={form.formState.errors.confirm}
              {...form.register("confirm")}
            />
            <Button type="submit" className="w-full" disabled={form.formState.isSubmitting}>
              {form.formState.isSubmitting ? <Loader2 className="animate-spin" aria-hidden /> : null}
              Set password
            </Button>
          </form>
        )}
      </CardContent>
    </Card>
  );
}
