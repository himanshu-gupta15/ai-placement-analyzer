import type { Metadata } from "next";

import { InterviewHistoryView } from "@/components/interviews/history-view";

export const metadata: Metadata = { title: "Mock interviews" };

export default function InterviewsPage() {
  return <InterviewHistoryView />;
}
