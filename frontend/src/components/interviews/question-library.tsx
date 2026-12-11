"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bookmark, BookmarkCheck, CheckCircle2, Circle, Loader2, MessageSquare, Sparkles, Trash2 } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { toast } from "sonner";

import {
  ConfirmButton,
  EmptyState,
  ErrorState,
  LoadingBlock,
  PageHeader,
  Pagination,
  humanize,
} from "@/components/app/common";
import { analysisTitle } from "@/components/analyses/shared";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { analyses, interviews, type QuestionQuery } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import type { Difficulty, QuestionCategory, QuestionResponse } from "@/lib/api/types";
import { keys } from "@/lib/query";

const DIFFICULTIES: Difficulty[] = ["easy", "medium", "hard"];
const ANY = "any";

export function useCategories() {
  return useQuery({ queryKey: keys.categories, queryFn: interviews.categories, staleTime: Infinity });
}

export function useCompletedAnalyses() {
  return useQuery({
    queryKey: keys.analyses({ status: "completed", page_size: 100 }),
    queryFn: () => analyses.list({ status: "completed", page_size: 100 }),
  });
}

function GenerateDialog({ onDone }: { onDone: () => void }) {
  const categories = useCategories();
  const completed = useCompletedAnalyses();
  const [open, setOpen] = useState(false);
  const [analysisId, setAnalysisId] = useState("");
  const [chosen, setChosen] = useState<QuestionCategory[]>([]);
  const [difficulty, setDifficulty] = useState<string>(ANY);
  const [count, setCount] = useState(10);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!analysisId) return setError("Choose an analysis; questions are tailored to it.");
    setBusy(true);
    setError(null);
    try {
      const result = await interviews.generate({
        analysis_id: analysisId,
        categories: chosen.length ? chosen : null,
        difficulty: difficulty === ANY ? null : (difficulty as Difficulty),
        count,
      });
      if (result.degraded) {
        toast.warning(result.message ?? "The AI generator was unavailable, so offline template questions were used.");
      } else {
        toast.success(`${result.created} questions added.`);
      }
      setOpen(false);
      onDone();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button><Sparkles aria-hidden /> Generate questions</Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <form onSubmit={submit} className="space-y-4" noValidate>
          <DialogHeader>
            <DialogTitle>Generate interview questions</DialogTitle>
            <DialogDescription>
              Questions are based on the job and your resume from an analysis. This can take up to a minute.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="gen-analysis">Analysis</Label>
            <Select value={analysisId} onValueChange={setAnalysisId}>
              <SelectTrigger id="gen-analysis" className="w-full">
                <SelectValue placeholder={completed.data?.items.length ? "Choose an analysis" : "No completed analyses yet"} />
              </SelectTrigger>
              <SelectContent>
                {completed.data?.items.map((a) => (
                  <SelectItem key={a.id} value={a.id}>{analysisTitle(a.documents)}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium">Categories (optional; we pick the most relevant otherwise)</legend>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {categories.data?.map((c) => (
                <label key={c.key} className="flex items-center gap-2 text-sm">
                  <Checkbox
                    checked={chosen.includes(c.key)}
                    onCheckedChange={(on) =>
                      setChosen((all) => (on === true ? [...all, c.key] : all.filter((k) => k !== c.key)))
                    }
                  />
                  {c.label}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <Label htmlFor="gen-difficulty">Difficulty</Label>
              <Select value={difficulty} onValueChange={setDifficulty}>
                <SelectTrigger id="gen-difficulty" className="w-full"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={ANY}>Mixed</SelectItem>
                  {DIFFICULTIES.map((d) => <SelectItem key={d} value={d}>{humanize(d)}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="gen-count">How many (1-20)</Label>
              <Input
                id="gen-count"
                type="number"
                min={1}
                max={20}
                value={count}
                onChange={(e) => setCount(Math.min(20, Math.max(1, Number(e.target.value) || 1)))}
              />
            </div>
          </div>
          {error ? (
            <Alert variant="destructive" role="alert"><AlertDescription>{error}</AlertDescription></Alert>
          ) : null}
          <DialogFooter>
            <Button type="submit" disabled={busy}>
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : null}
              {busy ? "Generating…" : "Generate"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function QuestionCard({ q, onChange }: { q: QuestionResponse; onChange: () => void }) {
  const toggle = async (body: { is_saved?: boolean; is_completed?: boolean }) => {
    try {
      await interviews.updateQuestion(q.id, body);
      onChange();
    } catch (err) {
      toast.error(errorMessage(err));
    }
  };
  return (
    <li className="rounded-lg border p-4">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="mb-1 flex flex-wrap items-center gap-2 text-xs">
            <Badge variant="secondary">{q.category_label}</Badge>
            <Badge variant="outline" className="font-normal">{humanize(q.difficulty)}</Badge>
            <span className="text-muted-foreground">{q.topic}</span>
            {q.source === "template" ? <span className="text-muted-foreground">Offline template</span> : null}
          </div>
          <p className="font-medium text-pretty">{q.question}</p>
        </div>
        <div className="flex shrink-0 gap-1">
          <Button
            variant="ghost"
            size="icon-sm"
            aria-pressed={q.is_saved}
            aria-label={q.is_saved ? "Remove from saved" : "Save question"}
            onClick={() => toggle({ is_saved: !q.is_saved })}
          >
            {q.is_saved ? <BookmarkCheck className="text-primary" aria-hidden /> : <Bookmark aria-hidden />}
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            aria-pressed={q.is_completed}
            aria-label={q.is_completed ? "Mark as not practised" : "Mark as practised"}
            onClick={() => toggle({ is_completed: !q.is_completed })}
          >
            {q.is_completed ? <CheckCircle2 className="text-success" aria-hidden /> : <Circle aria-hidden />}
          </Button>
          <ConfirmButton
            title="Delete this question?"
            description="It is removed from your library."
            variant="ghost"
            size="icon-sm"
            onConfirm={async () => {
              try {
                await interviews.removeQuestion(q.id);
                onChange();
              } catch (err) {
                toast.error(errorMessage(err));
              }
            }}
          >
            <Trash2 aria-hidden />
            <span className="sr-only">Delete question</span>
          </ConfirmButton>
        </div>
      </div>
      <details className="mt-2 text-sm">
        <summary className="cursor-pointer text-muted-foreground">Why it&apos;s asked, key points and a sample answer</summary>
        <div className="mt-2 space-y-2">
          {q.why_asked ? <p>{q.why_asked}</p> : null}
          {q.expected_concepts.length ? (
            <div className="flex flex-wrap gap-1">
              {q.expected_concepts.map((c) => <Badge key={c} variant="outline" className="font-normal">{c}</Badge>)}
            </div>
          ) : null}
          {q.sample_answer ? <p className="rounded-md bg-muted p-3 whitespace-pre-wrap">{q.sample_answer}</p> : null}
          {q.follow_up_questions.length ? (
            <div>
              <p className="text-xs font-medium text-muted-foreground uppercase">Possible follow-ups</p>
              <ul className="list-disc pl-5">{q.follow_up_questions.map((f) => <li key={f}>{f}</li>)}</ul>
            </div>
          ) : null}
        </div>
      </details>
    </li>
  );
}

export function QuestionLibraryView() {
  const queryClient = useQueryClient();
  const categories = useCategories();
  const [category, setCategory] = useState<string>(ANY);
  const [difficulty, setDifficulty] = useState<string>(ANY);
  const [show, setShow] = useState<"all" | "saved" | "todo" | "done">("all");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const q = useDeferredValue(search.trim());

  const query: QuestionQuery = {
    page,
    page_size: 20,
    q: q || undefined,
    category: category === ANY ? undefined : [category as QuestionCategory],
    difficulty: difficulty === ANY ? undefined : (difficulty as Difficulty),
    saved: show === "saved" ? true : undefined,
    completed: show === "done" ? true : show === "todo" ? false : undefined,
  };
  const filtered = Boolean(q) || category !== ANY || difficulty !== ANY || show !== "all";
  const list = useQuery({ queryKey: keys.questions(query), queryFn: () => interviews.questions(query) });
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["interviews", "questions"] });
    queryClient.invalidateQueries({ queryKey: keys.dashboard });
  };
  const reset = (fn: () => void) => {
    fn();
    setPage(1);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Question library"
        description="Practice questions tailored to your analyses. Save the ones you want to revisit."
        actions={<GenerateDialog onDone={refresh} />}
      />
      <Card>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap gap-2">
            <Input
              type="search"
              aria-label="Search questions"
              placeholder="Search questions"
              className="w-56"
              maxLength={200}
              value={search}
              onChange={(e) => reset(() => setSearch(e.target.value))}
            />
            <Select value={category} onValueChange={(v) => reset(() => setCategory(v))}>
              <SelectTrigger aria-label="Category" className="w-44"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={ANY}>All categories</SelectItem>
                {categories.data?.map((c) => <SelectItem key={c.key} value={c.key}>{c.label}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={difficulty} onValueChange={(v) => reset(() => setDifficulty(v))}>
              <SelectTrigger aria-label="Difficulty" className="w-36"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={ANY}>Any difficulty</SelectItem>
                {DIFFICULTIES.map((d) => <SelectItem key={d} value={d}>{humanize(d)}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={show} onValueChange={(v) => reset(() => setShow(v as typeof show))}>
              <SelectTrigger aria-label="Show" className="w-40"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All questions</SelectItem>
                <SelectItem value="saved">Saved</SelectItem>
                <SelectItem value="todo">Not practised</SelectItem>
                <SelectItem value="done">Practised</SelectItem>
              </SelectContent>
            </Select>
          </div>
          {list.data ? (
            <p className="text-xs text-muted-foreground">
              {list.data.counts.total} {filtered ? "matching" : "in your library"} · {list.data.counts.saved} saved · {list.data.counts.completed} practised
            </p>
          ) : null}
          {list.isError ? (
            <ErrorState error={list.error} onRetry={() => list.refetch()} />
          ) : !list.data ? (
            <LoadingBlock />
          ) : list.data.items.length === 0 ? (
            <EmptyState
              icon={MessageSquare}
              title={filtered ? "No questions match" : "No questions yet"}
              description={filtered ? "Try different filters." : "Generate questions from a completed analysis."}
            />
          ) : (
            <>
              <ul className="space-y-3">
                {list.data.items.map((item) => <QuestionCard key={item.id} q={item} onChange={refresh} />)}
              </ul>
              <Pagination page={page} pageSize={list.data.page_size} total={list.data.total} onPage={setPage} />
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
