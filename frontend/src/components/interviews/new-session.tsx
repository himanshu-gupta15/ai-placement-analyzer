"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { PageHeader, humanize } from "@/components/app/common";
import { analysisTitle } from "@/components/analyses/shared";
import { useCategories, useCompletedAnalyses } from "@/components/interviews/question-library";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { interviews } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import type { Difficulty, QuestionCategory } from "@/lib/api/types";

const NONE = "none";
const MIXED = "mixed";
const DURATIONS = [15, 30, 45, 60];

export function NewSessionView() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const categories = useCategories();
  const completed = useCompletedAnalyses();
  const [analysisId, setAnalysisId] = useState(NONE);
  const [role, setRole] = useState("");
  const [category, setCategory] = useState(MIXED);
  const [difficulty, setDifficulty] = useState<Difficulty>("medium");
  const [duration, setDuration] = useState(30);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const target = role.trim();
    if (target.length === 1) return setError("The target role needs at least 2 characters.");
    setBusy(true);
    setError(null);
    try {
      const session = await interviews.createSession({
        analysis_id: analysisId === NONE ? null : analysisId,
        target_role: target || null,
        category: category === MIXED ? null : (category as QuestionCategory),
        difficulty,
        duration_minutes: duration,
      });
      await queryClient.invalidateQueries({ queryKey: ["interviews", "sessions"] });
      router.push(`/interviews/${session.id}`);
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2">
        <Link href="/interviews"><ArrowLeft aria-hidden /> Mock interviews</Link>
      </Button>
      <PageHeader title="New mock interview" />
      <Card className="max-w-2xl">
        <CardHeader>
          <CardTitle>Set up your interview</CardTitle>
          <CardDescription>
            You&apos;ll answer one question at a time in writing. Each answer gets scored on six criteria, and weak
            answers may get a follow-up question.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={submit} className="space-y-5" noValidate>
            <div className="space-y-1.5">
              <Label htmlFor="s-analysis">Based on an analysis (recommended)</Label>
              <Select value={analysisId} onValueChange={setAnalysisId}>
                <SelectTrigger id="s-analysis" className="w-full"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>No analysis: general questions</SelectItem>
                  {completed.data?.items.map((a) => (
                    <SelectItem key={a.id} value={a.id}>{analysisTitle(a.documents)}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="s-role">Target role (optional)</Label>
              <Input
                id="s-role"
                maxLength={200}
                placeholder={analysisId === NONE ? "Software Engineer if left blank" : "Taken from the job description if blank"}
                value={role}
                onChange={(e) => setRole(e.target.value)}
              />
            </div>
            <div className="grid gap-4 sm:grid-cols-3">
              <div className="space-y-1.5">
                <Label htmlFor="s-category">Focus</Label>
                <Select value={category} onValueChange={setCategory}>
                  <SelectTrigger id="s-category" className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value={MIXED}>Mixed</SelectItem>
                    {categories.data?.map((c) => <SelectItem key={c.key} value={c.key}>{c.label}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="s-difficulty">Difficulty</Label>
                <Select value={difficulty} onValueChange={(v) => setDifficulty(v as Difficulty)}>
                  <SelectTrigger id="s-difficulty" className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {(["easy", "medium", "hard"] as const).map((d) => <SelectItem key={d} value={d}>{humanize(d)}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="s-duration">Length</Label>
                <Select value={String(duration)} onValueChange={(v) => setDuration(Number(v))}>
                  <SelectTrigger id="s-duration" className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {DURATIONS.map((d) => <SelectItem key={d} value={String(d)}>{d} minutes</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
            </div>
            {error ? (
              <Alert variant="destructive" role="alert"><AlertDescription>{error}</AlertDescription></Alert>
            ) : null}
            <Button type="submit" disabled={busy}>
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : null}
              {busy ? "Preparing questions…" : "Start interview"}
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
