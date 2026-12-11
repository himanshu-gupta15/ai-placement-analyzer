import type { Metadata } from "next";
import { Suspense } from "react";

import { CompareView } from "@/components/analyses/compare-view";
import { LoadingBlock } from "@/components/app/common";

export const metadata: Metadata = { title: "Compare analyses" };

export default function ComparePage() {
  return (
    <Suspense fallback={<LoadingBlock rows={4} />}>
      <CompareView />
    </Suspense>
  );
}
