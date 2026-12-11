import { Suspense } from "react";

import { LoadingBlock } from "@/components/app/common";
import { ResumeDetailView } from "@/components/resumes/resume-detail";

export default function ResumePage({ params }: PageProps<"/resumes/[id]">) {
  return (
    <Suspense fallback={<LoadingBlock rows={4} />}>
      <ResumeDetailView params={params} />
    </Suspense>
  );
}
