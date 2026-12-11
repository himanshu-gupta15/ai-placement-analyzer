import type { Metadata } from "next";

import { QuestionLibraryView } from "@/components/interviews/question-library";

export const metadata: Metadata = { title: "Question library" };

export default function QuestionsPage() {
  return <QuestionLibraryView />;
}
