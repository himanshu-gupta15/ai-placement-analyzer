import type { Metadata } from "next";

import { NewJobView } from "@/components/jobs/new-job";

export const metadata: Metadata = { title: "Add a job description" };

export default function NewJobPage() {
  return <NewJobView />;
}
