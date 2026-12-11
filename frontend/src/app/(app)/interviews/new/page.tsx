import type { Metadata } from "next";

import { NewSessionView } from "@/components/interviews/new-session";

export const metadata: Metadata = { title: "New mock interview" };

export default function NewInterviewPage() {
  return <NewSessionView />;
}
