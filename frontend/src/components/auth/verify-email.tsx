"use client";

import { useMutation } from "@tanstack/react-query";
import { CheckCircle2, Loader2, XCircle } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { auth } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";

export function VerifyEmail() {
  const token = useSearchParams().get("token");
  const verify = useMutation({ mutationFn: auth.verifyEmail });
  const started = useRef(false);

  useEffect(() => {
    // Tokens are single-use: submit exactly once (StrictMode mounts effects twice).
    if (token && !started.current) {
      started.current = true;
      verify.mutate(token);
    }
  }, [token, verify]);

  if (!token) {
    return (
      <Result
        ok={false}
        title="Missing verification link"
        body="Open the link from your email, or request a new one after logging in."
      />
    );
  }
  if (verify.isPending || verify.isIdle) {
    return (
      <Card>
        <CardContent className="flex items-center justify-center gap-2 py-10" role="status">
          <Loader2 className="animate-spin" aria-hidden /> Verifying your email…
        </CardContent>
      </Card>
    );
  }
  if (verify.isError) {
    return (
      <Result
        ok={false}
        title="This link didn't work"
        body={`${errorMessage(verify.error)} Log in and use "Resend email" to get a new link.`}
      />
    );
  }
  return <Result ok title="Email verified" body={verify.data.message} />;
}

function Result({ ok, title, body }: { ok: boolean; title: string; body: string }) {
  const Icon = ok ? CheckCircle2 : XCircle;
  return (
    <Card>
      <CardHeader className="text-center">
        <Icon
          className={`mx-auto mb-2 size-10 ${ok ? "text-success" : "text-destructive"}`}
          aria-hidden
        />
        <CardTitle className="text-xl">{title}</CardTitle>
        <CardDescription>{body}</CardDescription>
      </CardHeader>
      <CardContent>
        <Button asChild className="w-full">
          <Link href={ok ? "/dashboard" : "/login"}>{ok ? "Continue" : "Go to log in"}</Link>
        </Button>
      </CardContent>
    </Card>
  );
}
