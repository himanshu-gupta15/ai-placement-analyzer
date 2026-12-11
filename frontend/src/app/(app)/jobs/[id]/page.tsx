import { Suspense } from "react";

import { LoadingBlock } from "@/components/app/common";
import { JobDetailView } from "@/components/jobs/job-detail";

export default function JobPage({ params }: PageProps<"/jobs/[id]">) {
  return (
    <Suspense fallback={<LoadingBlock rows={4} />}>
      <JobDetailView params={params} />
    </Suspense>
  );
}
