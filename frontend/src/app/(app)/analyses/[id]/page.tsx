import { Suspense } from "react";

import { AnalysisDetailView } from "@/components/analyses/analysis-detail";
import { LoadingBlock } from "@/components/app/common";

export default function AnalysisPage({ params }: PageProps<"/analyses/[id]">) {
  return (
    <Suspense fallback={<LoadingBlock rows={5} />}>
      <AnalysisDetailView params={params} />
    </Suspense>
  );
}
