import { Suspense } from "react";

import { LoadingBlock } from "@/components/app/common";
import { SessionView } from "@/components/interviews/session-view";

export default function InterviewPage({ params }: PageProps<"/interviews/[id]">) {
  return (
    <Suspense fallback={<LoadingBlock rows={4} />}>
      <SessionView params={params} />
    </Suspense>
  );
}
