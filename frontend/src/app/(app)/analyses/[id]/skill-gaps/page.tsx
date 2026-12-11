import { Suspense } from "react";

import { SkillGapsView } from "@/components/analyses/skill-gaps";
import { LoadingBlock } from "@/components/app/common";

export default function SkillGapsPage({ params }: PageProps<"/analyses/[id]/skill-gaps">) {
  return (
    <Suspense fallback={<LoadingBlock rows={4} />}>
      <SkillGapsView params={params} />
    </Suspense>
  );
}
