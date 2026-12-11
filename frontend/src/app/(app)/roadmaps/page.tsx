import type { Metadata } from "next";

import { RoadmapsView } from "@/components/roadmaps/roadmaps-view";

export const metadata: Metadata = { title: "Roadmaps" };

export default function RoadmapsPage() {
  return <RoadmapsView />;
}
