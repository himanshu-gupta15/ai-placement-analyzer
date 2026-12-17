"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  ArrowUpRight,
  CheckCircle2,
  ChevronDown,
  CircleDashed,
  Download,
  Loader2,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Trash2,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { use, useState } from "react";
import { toast } from "sonner";

import { ConfirmButton, ErrorState, LoadingBlock, PageHeader, formatDate, humanize } from "@/components/app/common";
import { BandBadge } from "@/components/analyses/band-badge";
import { ANALYSIS_STEPS, BAND_COLOR, analysisTitle, resumeLabel, scoreBand, stepIndex } from "@/components/analyses/shared";
import { MATCH_STATUS, ScoreMeters, StatusBar } from "@/components/charts/charts";
import { ScoreRing } from "@/components/charts/score-ring";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { readBreakdown } from "@/lib/api/breakdown";
import { analyses } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import type { AnalysisDetailResponse, SkillMatchResponse } from "@/lib/api/types";
import { keys } from "@/lib/query";
import { cn } from "@/lib/utils";

const ACTIVE = new Set(["pending", "processing"]);
const PRIORITY_ORDER = { high: 0, medium: 1, low: 2 } as const;
const METHOD: Record<string, string> = {
  exact: "Exact match",
  alias: "Known alias",
  family: "Related skill",
  semantic: "Similar wording",
  none: "Not found",
};

function Progress({ a }: { a: AnalysisDetailResponse }) {
  const current = stepIndex(a.progress_step);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Loader2 className="size-5 animate-spin text-brand" aria-hidden /> Analysing…
        </CardTitle>
        <CardDescription>This usually takes under a minute. You can leave this page; it keeps running.</CardDescription>
      </CardHeader>
      <CardContent>
        <ol className="space-y-2" aria-live="polite">
          {ANALYSIS_STEPS.map((step, i) => {
            const done = i < current;
            const now = i === current;
            const Icon = done ? CheckCircle2 : now ? Loader2 : CircleDashed;
            return (
              <li key={step.key} className={cn("flex items-center gap-2 text-sm", !done && !now && "text-muted-foreground")}>
                <Icon className={cn("size-4", done && "text-success", now && "animate-spin text-brand")} aria-hidden />
                <span>{step.label}</span>
                <span className="sr-only">{done ? "(done)" : now ? "(in progress)" : "(waiting)"}</span>
              </li>
            );
          })}
        </ol>
      </CardContent>
    </Card>
  );
}

function ScoreHero({ a }: { a: AnalysisDetailResponse }) {
  const breakdown = readBreakdown(a.score_breakdown);
  const score = a.overall_score ?? 0;
  return (
    <Card className="[--card-spacing:--spacing(7)]">
      <CardContent className="grid justify-items-center gap-7 md:grid-cols-[auto_minmax(0,1fr)] md:items-center md:justify-items-start md:gap-9">
        <ScoreRing score={score} color={BAND_COLOR[scoreBand(score).tone]} />
        <div className="space-y-3.5">
          <p className="label-caps">Match score</p>
          <div className="flex flex-wrap items-center gap-2">
            <BandBadge score={score} className="h-7 px-2.5 text-[13px]" />
            <Badge variant="outline">Confidence: {humanize(a.confidence ?? "unknown")}</Badge>
            {breakdown.narrative?.source ? (
              <Badge variant="outline">
                <Sparkles aria-hidden />
                {breakdown.narrative.source === "llm" ? "Explanation written by AI" : "Explanation from templates"}
              </Badge>
            ) : null}
          </div>
          {a.summary ? <p className="max-w-2xl text-base leading-relaxed text-pretty">{a.summary}</p> : null}
          {breakdown.confidence_reasons.length ? (
            <ul className="list-disc pl-5 text-xs text-muted-foreground">
              {breakdown.confidence_reasons.map((r) => <li key={r}>{r}</li>)}
            </ul>
          ) : null}
          {a.degraded_steps.length ? (
            <p className="text-xs text-muted-foreground">
              Some optional steps were skipped ({a.degraded_steps.map(humanize).join(", ")}); the score itself is unaffected.
            </p>
          ) : null}
          <p className="text-[12.5px] text-muted-foreground">
            {breakdown.disclaimer ??
              "An estimate of keyword and evidence alignment between this resume and this job description - not a hiring decision."}
          </p>
        </div>
      </CardContent>
    </Card>
  );
}

function Components({ a }: { a: AnalysisDetailResponse }) {
  const { components } = readBreakdown(a.score_breakdown);
  if (!components.length) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Score breakdown</CardTitle>
        <CardDescription>Each part is scored from 0 to 100, then weighted. Parts that don&apos;t apply are left out.</CardDescription>
      </CardHeader>
      <CardContent>
        <ScoreMeters
          data={components.map((c) => {
            const value = c.evaluable && c.score !== null ? Math.round(c.score * 100) : null;
            return {
              key: c.key,
              label: c.label,
              weight: `${Math.round(c.effective_weight)}%`,
              value,
              color: BAND_COLOR[scoreBand(value ?? 0).tone],
              note: c.note,
            };
          })}
        />
      </CardContent>
    </Card>
  );
}

function SkillRow({ s }: { s: SkillMatchResponse }) {
  const info = MATCH_STATUS[s.status];
  const Icon = info.icon;
  return (
    <li className="py-3">
      <div className="flex flex-wrap items-center gap-2">
        <Icon className={cn("size-4 shrink-0", info.textClass)} aria-hidden />
        <span className="font-medium">{s.skill}</span>
        <Badge variant="outline">{info.label}</Badge>
        {s.method !== "none" ? <span className="text-xs text-muted-foreground">{METHOD[s.method] ?? s.method}</span> : null}
      </div>
      {s.explanation ? <p className="mt-1 pl-6 text-sm text-muted-foreground">{s.explanation}</p> : null}
      {s.evidence.length ? (
        <ul className="mt-2 space-y-1.5 pl-6">
          {s.evidence.slice(0, 3).map((e, i) => (
            <li key={i} className="quote-box">
              <q>{e.quote}</q>
              <span className="ml-1 text-xs text-muted-foreground">
                {[e.section_type ? humanize(e.section_type) : null, e.page ? `page ${e.page}` : null]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}

function Skills({ a }: { a: AnalysisDetailResponse }) {
  const counts: Record<string, number> = {};
  for (const s of a.skills) counts[s.status] = (counts[s.status] ?? 0) + 1;
  const groups = (["required", "preferred", "soft"] as const)
    .map((type) => ({ type, items: a.skills.filter((s) => s.requirement_type === type) }))
    .filter((g) => g.items.length);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Skills and evidence</CardTitle>
        <CardDescription>
          Matched means shown in experience or projects; partial means listed only or a related skill. Quotes are
          taken word for word from your resume.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <StatusBar counts={counts} />
        {groups.length === 0 ? <p className="text-sm text-muted-foreground">No skills were checked.</p> : null}
        <Tabs defaultValue={groups[0]?.type}>
          <TabsList>
            {groups.map((g) => (
              <TabsTrigger key={g.type} value={g.type}>
                {humanize(g.type)} ({g.items.length})
              </TabsTrigger>
            ))}
          </TabsList>
          {groups.map((g) => (
            <TabsContent key={g.type} value={g.type}>
              <ul className="divide-y">
                {g.items.map((s) => <SkillRow key={s.id} s={s} />)}
              </ul>
            </TabsContent>
          ))}
        </Tabs>
      </CardContent>
    </Card>
  );
}

function Narrative({ a }: { a: AnalysisDetailResponse }) {
  const n = readBreakdown(a.score_breakdown).narrative;
  const strengths = n?.strengths ?? [];
  const improvements = n?.improvements ?? [];
  if (!strengths.length && !improvements.length) return null;
  return (
    <div className="grid gap-6 md:grid-cols-2">
      <Card>
        <CardHeader><CardTitle>Strengths</CardTitle></CardHeader>
        <CardContent>
          <ul className="space-y-3 text-sm">
            {strengths.map((p, i) => (
              <li key={i} className="flex gap-2">
                <CheckCircle2 className="mt-0.5 size-4.5 shrink-0 text-success" aria-hidden />
                <div>
                  {p.point}
                  {p.evidence_quote ? <q className="mt-1 block text-xs text-muted-foreground italic">{p.evidence_quote}</q> : null}
                </div>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>To improve</CardTitle></CardHeader>
        <CardContent>
          <ul className="space-y-3 text-sm">
            {improvements.map((p, i) => (
              <li key={i} className="flex gap-2">
                <ArrowUpRight className="mt-0.5 size-4.5 shrink-0 text-brand" aria-hidden />
                <div>
                  {p.point}
                  {p.related_skill ? <Badge variant="outline" className="ml-2">{p.related_skill}</Badge> : null}
                </div>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}

function GapsAndRecommendations({ a }: { a: AnalysisDetailResponse }) {
  const recs = [...a.recommendations].sort((x, y) => PRIORITY_ORDER[x.priority] - PRIORITY_ORDER[y.priority]);
  const gaps = [...a.gaps].sort((x, y) => x.roadmap_order - y.roadmap_order);
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle>Gaps to close, in order</CardTitle>
          <CardDescription>Start at the top; these matter most for this job.</CardDescription>
        </CardHeader>
        <CardContent>
          {gaps.length === 0 ? <p className="text-sm text-muted-foreground">No gaps found.</p> : null}
          <ol className="space-y-3">
            {gaps.map((g, i) => (
              <li key={`${g.skill}-${g.gap_type}`} className="flex gap-2.5 text-sm">
                <span className="grid size-5 shrink-0 place-items-center rounded-md bg-muted font-mono text-[11px]" aria-hidden>
                  {i + 1}
                </span>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{g.skill}</span>
                    <Badge variant="outline">{humanize(g.gap_type)}</Badge>
                    <span className="text-xs text-muted-foreground">{humanize(g.priority)} priority</span>
                  </div>
                  {g.why_it_matters ? <p className="mt-0.5 text-muted-foreground">{g.why_it_matters}</p> : null}
                </div>
              </li>
            ))}
          </ol>
          {gaps.length ? (
            <Button asChild variant="outline" size="sm" className="mt-4">
              <Link href={`/analyses/${a.id}/skill-gaps`}>See learning plan for these gaps</Link>
            </Button>
          ) : null}
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Recommendations</CardTitle></CardHeader>
        <CardContent>
          {recs.length === 0 ? <p className="text-sm text-muted-foreground">No recommendations.</p> : null}
          <ul className="space-y-3">
            {recs.map((r, i) => (
              <li key={i} className="text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{r.title}</span>
                  <Badge variant="outline">{humanize(r.category)}</Badge>
                  <span className="text-xs text-muted-foreground">{humanize(r.priority)} priority</span>
                </div>
                <p className="mt-0.5 text-muted-foreground">{r.detail}</p>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}

function AtsChecks({ a }: { a: AnalysisDetailResponse }) {
  const checks = readBreakdown(a.score_breakdown).ats_checks ?? [];
  if (!checks.length) return null;
  const passed = checks.filter((c) => c.passed).length;
  return (
    <Card>
      <CardHeader>
        <CardTitle>ATS readability</CardTitle>
        <CardDescription>{passed} of {checks.length} checks passed.</CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="grid gap-2.5">
          {checks.map((c) => (
            <li key={c.key} className="flex gap-2 text-sm">
              {c.passed ? (
                <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-hidden />
              ) : (
                <XCircle className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden />
              )}
              <span>
                <span className="font-medium">{humanize(c.key)}</span>
                <span className="sr-only">{c.passed ? " passed" : " failed"}</span>
                {!c.passed ? <span className="block text-muted-foreground">{c.tip}</span> : null}
              </span>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

function Reproducibility({ a }: { a: AnalysisDetailResponse }) {
  const r = a.reproducibility;
  return (
    <details className="rounded-xl border bg-card p-5 text-sm">
      <summary className="cursor-pointer font-medium">How this was calculated</summary>
      <dl className="mt-3 grid gap-x-6 gap-y-1 text-xs sm:grid-cols-2">
        {[
          ["Scoring version", r.scoring_version],
          ["Explanation model", `${r.llm_provider} / ${r.llm_model}`],
          ["Prompt version", r.prompt_version],
          ["Embeddings", `${r.embedding_provider} / ${r.embedding_model} (${r.embedding_dim}d)`],
          ["Config hash", r.config_hash.slice(0, 12)],
          ["Input hash", r.input_hash.slice(0, 12)],
        ].map(([k, v]) => (
          <div key={k} className="flex gap-2">
            <dt className="text-muted-foreground">{k}</dt>
            <dd className="font-mono">{v}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

export function AnalysisDetailView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const router = useRouter();
  const queryClient = useQueryClient();
  const [acting, setActing] = useState(false);
  const analysis = useQuery({
    queryKey: keys.analysis(id),
    queryFn: () => analyses.get(id),
    refetchInterval: (q) => (ACTIVE.has(q.state.data?.status ?? "") ? 2000 : false),
  });

  if (analysis.isError) return <ErrorState error={analysis.error} onRetry={() => analysis.refetch()} />;
  if (!analysis.data) return <LoadingBlock rows={5} />;
  const a = analysis.data;

  const act = async (fn: () => Promise<{ id: string }>, message: string) => {
    setActing(true);
    try {
      const next = await fn();
      await queryClient.invalidateQueries({ queryKey: ["analyses"] });
      toast.success(message);
      if (next.id !== a.id) router.push(`/analyses/${next.id}`);
      else await analysis.refetch();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setActing(false);
    }
  };
  const save = (format: "pdf" | "md" | "json") =>
    analyses.downloadReport(a.id, format).catch((err) => toast.error(errorMessage(err)));

  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-3">
        <Link href="/analyses"><ArrowLeft aria-hidden /> Analyses</Link>
      </Button>
      <PageHeader
        eyebrow={`Analysis · ${formatDate(a.completed_at ?? a.created_at, true)}`}
        title={analysisTitle(a.documents)}
        description={`Compared with ${resumeLabel(a.documents)}`}
        actions={
          <>
            {a.status === "completed" ? (
              <>
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="outline">
                      <Download aria-hidden /> Download report <ChevronDown aria-hidden />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuItem onSelect={() => save("pdf")}>PDF</DropdownMenuItem>
                    <DropdownMenuItem onSelect={() => save("md")}>Markdown</DropdownMenuItem>
                    <DropdownMenuItem onSelect={() => save("json")}>JSON</DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
                <Button variant="outline" disabled={acting} onClick={() => act(() => analyses.rerun(a.id), "Started a fresh analysis.")}>
                  <RefreshCw aria-hidden /> Rerun
                </Button>
                {a.gaps.length ? (
                  <Button asChild>
                    <Link href={`/analyses/${a.id}/skill-gaps`}>Build roadmap</Link>
                  </Button>
                ) : null}
              </>
            ) : null}
            <ConfirmButton
              title="Delete this analysis?"
              description="The score, evidence, gaps and recommendations are deleted. Your resume and job description stay."
              onConfirm={async () => {
                try {
                  await analyses.remove(a.id);
                  await queryClient.invalidateQueries({ queryKey: ["analyses"] });
                  await queryClient.invalidateQueries({ queryKey: ["dashboard"] });
                  toast.success("Analysis deleted.");
                  router.push("/analyses");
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

      {ACTIVE.has(a.status) ? <Progress a={a} /> : null}

      {a.status === "failed" ? (
        <Alert variant="destructive">
          <XCircle aria-hidden />
          <AlertTitle>The analysis didn&apos;t finish</AlertTitle>
          <AlertDescription className="space-y-2">
            <p>{a.error_message ?? "Something went wrong."}</p>
            <Button variant="outline" size="sm" disabled={acting} onClick={() => act(() => analyses.retry(a.id), "Retrying.")}>
              <RotateCcw aria-hidden /> Try again
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}

      {a.status === "completed" ? (
        <>
          <ScoreHero a={a} />
          <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
            <div className="space-y-6">
              <Components a={a} />
              <AtsChecks a={a} />
            </div>
            <Skills a={a} />
          </div>
          <Narrative a={a} />
          <GapsAndRecommendations a={a} />
          <Reproducibility a={a} />
        </>
      ) : null}
    </div>
  );
}
