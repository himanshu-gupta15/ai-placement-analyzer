import type { Metadata } from "next";

import { JobsView } from "@/components/jobs/jobs-view";

export const metadata: Metadata = { title: "Job descriptions" };

export default function JobsPage() {
  return <JobsView />;
}
