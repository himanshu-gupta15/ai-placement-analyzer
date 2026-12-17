"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, CheckCircle2, Download, Flag, Loader2, Mic, RotateCcw, SkipForward, Square, Trash2, XCircle } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { use, useState } from "react";
import { toast } from "sonner";

import { ConfirmButton, ErrorState, LoadingBlock, PageHeader, StatusBadge, humanize } from "@/components/app/common";
import { HBarChart } from "@/components/charts/charts";
import { ANSWER_MAX_CHARS, CRITERIA, SCORE_MAX, criteriaBars } from "@/components/interviews/shared";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import { Textarea } from "@/components/ui/textarea";
import { useSpeechInput } from "@/hooks/use-speech-input";
import { interviews } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import type { AnsweredQuestion, SessionDetailResponse } from "@/lib/api/types";
import { keys } from "@/lib/query";
import { appendSpeech } from "@/lib/speech";

function List({ title, items }: { title: string; items: string[] }) {
  if (!items.length) return null;
  return (
    <div>
      <p className="text-xs font-medium text-muted-foreground uppercase">{title}</p>
      <ul className="list-disc pl-5">{items.map((i) => <li key={i}>{i}</li>)}</ul>
    </div>
  );
}

function Feedback({
  item,
  onRetry,
  retrying,
}: {
  item: AnsweredQuestion;
  onRetry: () => void;
  retrying: boolean;
}) {
  return (
    <li className="rounded-xl border bg-card p-4 text-sm">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted-foreground">Q{item.order_index + 1}</span>
        {item.kind === "follow_up" ? <Badge variant="secondary">Follow-up</Badge> : null}
        {item.category ? <Badge variant="outline" className="font-normal">{humanize(item.category)}</Badge> : null}
        {item.status === "evaluated" && item.overall_score !== null ? (
          <span className="ml-auto font-semibold tabular-nums">{item.overall_score}/{SCORE_MAX}</span>
        ) : (
          <span className="ml-auto">
            <StatusBadge
              status={item.status === "skipped" ? "abandoned" : item.status === "evaluation_failed" ? "failed" : "processing"}
              label={item.status === "skipped" ? "Skipped" : item.status === "evaluation_failed" ? "Not evaluated" : "Evaluating"}
            />
          </span>
        )}
      </div>
      <p className="font-medium">{item.question}</p>
      {item.answer ? (
        <details className="mt-2">
          <summary className="cursor-pointer text-muted-foreground">Your answer</summary>
          <p className="mt-1 whitespace-pre-wrap">{item.answer}</p>
        </details>
      ) : null}
      {item.status === "evaluation_failed" ? (
        <Alert className="mt-3">
          <XCircle aria-hidden />
          <AlertTitle>We couldn&apos;t evaluate this answer</AlertTitle>
          <AlertDescription>
            <p>Your answer is saved and wasn&apos;t scored, so it doesn&apos;t count against you.</p>
            <Button size="sm" variant="outline" className="mt-2" disabled={retrying} onClick={onRetry}>
              <RotateCcw aria-hidden /> Try evaluating again
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}
      {item.status === "evaluated" ? (
        <div className="mt-3 space-y-3">
          {item.feedback ? <p>{item.feedback}</p> : null}
          <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-xs sm:grid-cols-3">
            {CRITERIA.map((c) => (
              <div key={c.key} className="flex justify-between gap-2">
                <dt className="text-muted-foreground">{c.label}</dt>
                <dd className="tabular-nums">{item.criterion_scores[c.key] ?? "n/a"}</dd>
              </div>
            ))}
          </dl>
          <div className="grid gap-3 sm:grid-cols-2">
            <List title="Strengths" items={item.strengths} />
            <List title="To work on" items={item.weaknesses} />
            <List title="Missing concepts" items={item.missing_concepts} />
            <List title="How to improve" items={item.improvements} />
          </div>
          {item.example_answer ? (
            <details>
              <summary className="cursor-pointer text-muted-foreground">Example of a strong answer</summary>
              <p className="mt-1 rounded-md bg-muted p-3 whitespace-pre-wrap">{item.example_answer}</p>
            </details>
          ) : null}
          {item.evaluation_source === "template" ? (
            <p className="text-xs text-muted-foreground">Scored by the offline estimator (AI evaluation was unavailable).</p>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

function Summary({ s }: { s: SessionDetailResponse }) {
  const summary = s.summary as Record<string, unknown>;
  const criteria = (summary.criteria ?? {}) as Record<string, number | null>;
  const num = (k: string) => (typeof summary[k] === "number" ? (summary[k] as number) : 0);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Session summary</CardTitle>
        <CardDescription>
          {num("evaluated")} answers scored · {num("skipped")} skipped · {num("follow_ups")} follow-ups
          {num("unevaluated") ? ` · ${num("unevaluated")} couldn't be evaluated` : ""}
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-6 md:grid-cols-[auto_1fr]">
        <div>
          <p className="text-sm text-muted-foreground">Average score</p>
          <p className="text-5xl font-semibold tabular-nums">
            {s.overall ?? "-"}
            <span className="text-xl text-muted-foreground">/{SCORE_MAX}</span>
          </p>
        </div>
        {Object.values(criteria).some((v) => v !== null) ? (
          <HBarChart data={criteriaBars(criteria)} max={SCORE_MAX} ariaLabel="Average score for each criterion in this session, out of 10" />
        ) : (
          <p className="text-sm text-muted-foreground">No answers were scored in this session.</p>
        )}
      </CardContent>
    </Card>
  );
}

export function SessionView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const router = useRouter();
  const queryClient = useQueryClient();
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState<null | "answer" | "skip" | "finish" | "retry">(null);
  const voice = useSpeechInput({
    onText: (text) => setAnswer((prev) => appendSpeech(prev, text, ANSWER_MAX_CHARS)),
    onError: (message) => toast.error(message),
  });
  const session = useQuery({ queryKey: keys.session(id), queryFn: () => interviews.session(id) });

  if (session.isError) return <ErrorState error={session.error} onRetry={() => session.refetch()} />;
  if (!session.data) return <LoadingBlock rows={4} />;
  const s = session.data;
  const current = s.current;
  const active = s.status === "active";

  // What will be submitted: includes words the browser heard but hasn't settled yet.
  const fullAnswer = appendSpeech(answer, voice.interim, ANSWER_MAX_CHARS);

  const run = async (kind: NonNullable<typeof busy>, fn: () => Promise<SessionDetailResponse>, after?: () => void) => {
    voice.cancel();
    setBusy(kind);
    try {
      const next = await fn();
      queryClient.setQueryData(keys.session(id), next);
      after?.();
      if (next.status !== "active") {
        await queryClient.invalidateQueries({ queryKey: ["interviews"] });
        await queryClient.invalidateQueries({ queryKey: keys.dashboard });
      }
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!current) return;
    const text = fullAnswer.trim();
    if (!text) return toast.error("Write or speak an answer, or skip the question.");
    setAnswer(fullAnswer);
    run("answer", () => interviews.answer(id, current.response_id, text), () => setAnswer(""));
  };

  const answered = [...s.answered].sort((a, b) => b.order_index - a.order_index);
  const p = s.progress;

  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-3">
        <Link href="/interviews"><ArrowLeft aria-hidden /> Mock interviews</Link>
      </Button>
      <PageHeader
        title={s.target_role}
        description={`${s.category ? humanize(s.category) : "Mixed"} · ${humanize(s.difficulty)} · ${s.duration_minutes} minutes`}
        actions={
          <>
            {active ? (
              <ConfirmButton
                title="Finish the interview now?"
                description="Unanswered questions aren't scored. You'll see your summary straight away."
                confirmLabel="Finish"
                variant="outline"
                onConfirm={() => run("finish", () => interviews.finish(id))}
              >
                <Flag aria-hidden /> Finish
              </ConfirmButton>
            ) : (
              <Button variant="outline" onClick={() => interviews.downloadReport(id).catch((e) => toast.error(errorMessage(e)))}>
                <Download aria-hidden /> PDF
              </Button>
            )}
            <ConfirmButton
              title="Delete this interview?"
              description="Your answers and feedback are deleted permanently."
              variant="ghost"
              onConfirm={async () => {
                try {
                  await interviews.removeSession(id);
                  await queryClient.invalidateQueries({ queryKey: ["interviews"] });
                  router.push("/interviews");
                } catch (err) {
                  toast.error(errorMessage(err));
                }
              }}
            >
              <Trash2 aria-hidden /> Delete
            </ConfirmButton>
          </>
        }
      />

      <div className="space-y-1">
        <Progress
          value={p.planned_questions ? Math.min(100, (p.answered / p.planned_questions) * 100) : 0}
          aria-label="Interview progress"
        />
        <p className="text-xs text-muted-foreground">
          {p.answered} of {p.planned_questions} questions done · follow-ups {p.follow_ups_used}/{p.max_follow_ups}
        </p>
      </div>

      {active && current ? (
        <Card>
          <form onSubmit={submit} className="flex flex-col gap-(--card-spacing)">
            <CardHeader>
              <CardDescription className="flex flex-wrap items-center gap-2">
                <span>Question {current.order_index + 1}</span>
                {current.kind === "follow_up" ? <Badge variant="secondary">Follow-up</Badge> : null}
                {current.difficulty ? <Badge variant="outline" className="font-normal">{humanize(current.difficulty)}</Badge> : null}
                {current.topic ? <span>{current.topic}</span> : null}
              </CardDescription>
              <CardTitle className="text-lg leading-snug text-pretty" id="current-question">{current.question}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-1.5">
              <div className="flex items-baseline justify-between">
                <Label htmlFor="answer">Your answer</Label>
                <span className="text-xs text-muted-foreground tabular-nums" aria-live="polite">
                  {answer.length.toLocaleString()} / {ANSWER_MAX_CHARS.toLocaleString()}
                </span>
              </div>
              <Textarea
                id="answer"
                rows={8}
                maxLength={ANSWER_MAX_CHARS}
                aria-describedby="current-question"
                value={answer}
                disabled={busy !== null}
                onChange={(e) => setAnswer(e.target.value)}
                placeholder="Answer as you would out loud: explain your reasoning, trade-offs and an example."
              />
              {voice.listening || voice.interim ? (
                <p className="text-sm text-muted-foreground">
                  <span className="mr-2 inline-block size-2 animate-pulse rounded-full bg-destructive" aria-hidden />
                  {voice.interim || "Listening… speak your answer."}
                </p>
              ) : null}
              <p className="text-xs text-muted-foreground">
                {voice.supported
                  ? "Speaking turns your voice into text you can edit before submitting. Your browser does this and may send the audio to its own speech service; we only receive the text you submit."
                  : "Voice answers aren't available in this browser. Try the latest Chrome, Edge or Safari."}
              </p>
            </CardContent>
            <CardFooter className="mt-4 flex flex-wrap gap-2">
              <Button type="submit" disabled={busy !== null || !fullAnswer.trim()}>
                {busy === "answer" ? <Loader2 className="animate-spin" aria-hidden /> : <CheckCircle2 aria-hidden />}
                {busy === "answer" ? "Evaluating…" : "Submit answer"}
              </Button>
              {voice.supported ? (
                <Button
                  type="button"
                  variant={voice.listening ? "destructive" : "outline"}
                  disabled={busy !== null}
                  onClick={voice.listening ? voice.stop : voice.start}
                >
                  {voice.listening ? <Square aria-hidden /> : <Mic aria-hidden />}
                  {voice.listening ? "Stop speaking" : "Speak answer"}
                </Button>
              ) : null}
              <Button
                type="button"
                variant="outline"
                disabled={busy !== null}
                onClick={() => run("skip", () => interviews.skip(id, current.response_id), () => setAnswer(""))}
              >
                <SkipForward aria-hidden /> Skip
              </Button>
            </CardFooter>
          </form>
        </Card>
      ) : null}

      {active && !current ? (
        <Alert>
          <AlertTitle>All questions answered</AlertTitle>
          <AlertDescription>
            <Button size="sm" className="mt-2" disabled={busy !== null} onClick={() => run("finish", () => interviews.finish(id))}>
              <Flag aria-hidden /> See my summary
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}

      {!active ? <Summary s={s} /> : null}

      {answered.length ? (
        <section aria-labelledby="feedback-heading" className="space-y-3">
          <h2 id="feedback-heading" className="text-lg font-semibold">Feedback</h2>
          <ul className="space-y-3" aria-live="polite">
            {answered.map((item) => (
              <Feedback
                key={item.response_id}
                item={item}
                retrying={busy === "retry"}
                onRetry={() => run("retry", () => interviews.retryEvaluation(id, item.response_id))}
              />
            ))}
          </ul>
        </section>
      ) : null}

      <p className="text-xs text-muted-foreground">{s.disclaimer}</p>
    </div>
  );
}
