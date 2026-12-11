import { Suspense } from "react";

import { LoadingBlock } from "@/components/app/common";
import { RoadmapDetailView } from "@/components/roadmaps/roadmap-detail";

export default function RoadmapPage({ params }: PageProps<"/roadmaps/[id]">) {
  return (
    <Suspense fallback={<LoadingBlock rows={4} />}>
      <RoadmapDetailView params={params} />
    </Suspense>
  );
}
