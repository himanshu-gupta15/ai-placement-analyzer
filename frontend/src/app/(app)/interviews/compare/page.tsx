import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingBlock } from "@/components/app/common";
import { CompareSessionsView } from "@/components/interviews/compare-sessions";

export const metadata: Metadata = { title: "Compare interviews" };

export default function CompareInterviewsPage() {
  return (
    <Suspense fallback={<LoadingBlock rows={3} />}>
      <CompareSessionsView />
    </Suspense>
  );
}
