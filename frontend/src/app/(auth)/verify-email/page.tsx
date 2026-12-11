import type { Metadata } from "next";
import { Suspense } from "react";

import { VerifyEmail } from "@/components/auth/verify-email";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "Verify email" };

export default function VerifyEmailPage() {
  return (
    <Suspense fallback={<Skeleton className="h-48 w-full" />}>
      <VerifyEmail />
    </Suspense>
  );
}
