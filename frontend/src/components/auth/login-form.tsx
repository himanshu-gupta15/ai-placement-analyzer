"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { Loader2, ShieldAlert } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import type { z } from "zod";

import { TextField } from "@/components/app/form-field";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { auth } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import { keys } from "@/lib/query";
import { loginSchema, safeNext } from "@/lib/validation";

const REASONS: Record<string, string> = {
  SESSION_EXPIRED: "Your session expired. Please log in again.",
  SESSION_REVOKED: "You were signed out. Please log in again.",
  NOT_AUTHENTICATED: "Please log in to continue.",
  INVALID_TOKEN: "Please log in again.",
};

export function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const reason = params.get("reason");
  const form = useForm<z.infer<typeof loginSchema>>({
    resolver: zodResolver(loginSchema),
    defaultValues: { email: "", password: "" },
  });

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null);
    try {
      const session = await auth.login(values);
      queryClient.setQueryData(keys.me, session.user);
      router.replace(safeNext(params.get("next")));
    } catch (err) {
      setError(errorMessage(err));
    }
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">Log in</CardTitle>
        <CardDescription>Welcome back. Pick up where you left off.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {reason === "REFRESH_TOKEN_REUSED" ? (
          <Alert variant="destructive">
            <ShieldAlert aria-hidden />
            <AlertTitle>We signed you out to protect your account</AlertTitle>
            <AlertDescription>
              Your session was used from two places at once. If that wasn&apos;t you, change your
              password after logging in.
            </AlertDescription>
          </Alert>
        ) : reason && REASONS[reason] ? (
          <Alert>
            <AlertDescription>{REASONS[reason]}</AlertDescription>
          </Alert>
        ) : null}
        {error ? (
          <Alert variant="destructive" role="alert">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : null}
        <form onSubmit={onSubmit} noValidate className="space-y-4">
          <TextField
            id="email"
            label="Email"
            type="email"
            autoComplete="email"
            error={form.formState.errors.email}
            {...form.register("email")}
          />
          <TextField
            id="password"
            label="Password"
            type="password"
            autoComplete="current-password"
            error={form.formState.errors.password}
            {...form.register("password")}
          />
          <div className="flex justify-end">
            <Link href="/forgot-password" className="text-sm text-primary hover:underline">
              Forgot password?
            </Link>
          </div>
          <Button type="submit" className="w-full" disabled={form.formState.isSubmitting}>
            {form.formState.isSubmitting ? <Loader2 className="animate-spin" aria-hidden /> : null}
            Log in
          </Button>
        </form>
        <p className="text-center text-sm text-muted-foreground">
          New here?{" "}
          <Link href="/register" className="text-primary hover:underline">
            Create an account
          </Link>
        </p>
      </CardContent>
    </Card>
  );
}
