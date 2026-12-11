"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Loader2, MailCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { useForm } from "react-hook-form";
import type { z } from "zod";

import { TextField } from "@/components/app/form-field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { auth } from "@/lib/api/endpoints";
import { errorMessage, fieldErrors } from "@/lib/api/errors";
import { registerSchema } from "@/lib/validation";

export function RegisterForm() {
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const form = useForm<z.infer<typeof registerSchema>>({
    resolver: zodResolver(registerSchema),
    defaultValues: { full_name: "", email: "", password: "", confirm: "" },
  });

  const onSubmit = form.handleSubmit(async ({ full_name, email, password }) => {
    setError(null);
    try {
      await auth.register({ full_name, email, password });
      setSentTo(email);
    } catch (err) {
      const fields = fieldErrors(err);
      for (const [name, message] of Object.entries(fields)) {
        if (name === "full_name" || name === "email" || name === "password") {
          form.setError(name, { message });
        }
      }
      setError(errorMessage(err));
    }
  });

  if (sentTo) {
    return (
      <Card>
        <CardHeader className="items-center text-center">
          <MailCheck className="mx-auto mb-2 size-10 text-primary" aria-hidden />
          <CardTitle className="text-xl">Check your email</CardTitle>
          <CardDescription>
            If {sentTo} can be registered, we&apos;ve sent a verification link to it. Open it,
            then log in.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Button asChild className="w-full">
            <Link href="/login">Go to log in</Link>
          </Button>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">Create your account</CardTitle>
        <CardDescription>Free during the beta. No card required.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {error ? (
          <Alert variant="destructive" role="alert">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : null}
        <form onSubmit={onSubmit} noValidate className="space-y-4">
          <TextField
            id="full_name"
            label="Full name"
            autoComplete="name"
            error={form.formState.errors.full_name}
            {...form.register("full_name")}
          />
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
            autoComplete="new-password"
            description="At least 10 characters. A long phrase works well; avoid common passwords."
            error={form.formState.errors.password}
            {...form.register("password")}
          />
          <TextField
            id="confirm"
            label="Confirm password"
            type="password"
            autoComplete="new-password"
            error={form.formState.errors.confirm}
            {...form.register("confirm")}
          />
          <Button type="submit" className="w-full" disabled={form.formState.isSubmitting}>
            {form.formState.isSubmitting ? <Loader2 className="animate-spin" aria-hidden /> : null}
            Create account
          </Button>
        </form>
        <p className="text-center text-sm text-muted-foreground">
          Already have an account?{" "}
          <Link href="/login" className="text-primary hover:underline">
            Log in
          </Link>
        </p>
      </CardContent>
    </Card>
  );
}
