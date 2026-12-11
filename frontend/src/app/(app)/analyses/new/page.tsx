import type { Metadata } from "next";
import { Suspense } from "react";

import { NewAnalysisView } from "@/components/analyses/new-analysis";
import { LoadingBlock } from "@/components/app/common";

export const metadata: Metadata = { title: "New analysis" };

export default function NewAnalysisPage() {
  return (
    <Suspense fallback={<LoadingBlock rows={3} />}>
      <NewAnalysisView />
    </Suspense>
  );
}
