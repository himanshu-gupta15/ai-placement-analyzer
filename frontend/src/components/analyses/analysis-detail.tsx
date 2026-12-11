"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ChevronDown,
  CircleDashed,
  Download,
  Loader2,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Target,
  Trash2,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { use, useState } from "react";
import { toast } from "sonner";

import { ConfirmButton, ErrorState, LoadingBlock, PageHeader, formatDate, humanize } from "@/components/app/common";
import { ANALYSIS_STEPS, analysisTitle, resumeLabel, scoreBand, stepIndex } from "@/components/analyses/shared";
import { HBarChart, MATCH_STATUS, StatusBar } from "@/components/charts/charts";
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
const TONE = {
  good: { icon: CheckCircle2, className: "text-success" },
  warning: { icon: AlertTriangle, className: "text-warning" },
  critical: { icon: XCircle, className: "text-destructive" },
} as const;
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
          <Loader2 className="size-5 animate-spin text-primary" aria-hidden /> Analysing…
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
                <Icon className={cn("size-4", done && "text-success", now && "animate-spin text-primary")} aria-hidden />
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
  const band = scoreBand(score);
  const tone = TONE[band.tone];
  return (
    <Card>
      <CardContent className="grid gap-6 md:grid-cols-[auto_1fr] md:items-center">
        <div className="text-center md:text-left">
          <p className="text-sm text-muted-foreground">Match score</p>
          <p className="text-6xl font-semibold tracking-tight tabular-nums">
            {Math.round(score)}
            <span className="text-2xl text-muted-foreground">/100</span>
          </p>
          <p className="mt-1 inline-flex items-center gap-1.5 text-sm font-medium">
            <tone.icon className={cn("size-4", tone.className)} aria-hidden /> {band.label}
          </p>
        </div>
        <div className="space-y-3">
          {a.summary ? <p className="text-pretty">{a.summary}</p> : null}
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <Badge variant="outline">Confidence: {humanize(a.confidence ?? "unknown")}</Badge>
            {breakdown.narrative?.source ? (
              <Badge variant="outline" className="gap-1">
                <Sparkles className="size-3" aria-hidden />
                {breakdown.narrative.source === "llm" ? "Explanation written by AI" : "Explanation from templates"}
              </Badge>
            ) : null}
          </div>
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
          <p className="text-xs text-muted-foreground">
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
        <HBarChart
          ariaLabel="Score for each part of the analysis, out of 100"
          max={100}
          data={components.map((c) => ({
            label: c.label,
            value: c.evaluable && c.score !== null ? Math.round(c.score * 100) : null,
            hint: c.evaluable
              ? `Weight ${Math.round(c.effective_weight)}%${c.note ? ` · ${c.note}` : ""}`
              : (c.note ?? "Not assessed"),
          }))}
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
        <Badge variant="outline" className="font-normal">{info.label}</Badge>
        {s.method !== "none" ? <span className="text-xs text-muted-foreground">{METHOD[s.method] ?? s.method}</span> : null}
      </div>
      {s.explanation ? <p className="mt-1 pl-6 text-sm text-muted-foreground">{s.explanation}</p> : null}
      {s.evidence.length ? (
        <ul className="mt-2 space-y-1.5 pl-6">
          {s.evidence.slice(0, 3).map((e, i) => (
            <li key={i} className="border-l-2 pl-3 text-sm">
              <q className="italic">{e.quote}</q>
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
                <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-hidden />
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
                <Target className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden />
                <div>
                  {p.point}
                  {p.related_skill ? <Badge variant="outline" className="ml-2 font-normal">{p.related_skill}</Badge> : null}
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
          <CardTitle>Gaps</CardTitle>
          <CardDescription>In the order we suggest working on them.</CardDescription>
        </CardHeader>
        <CardContent>
          {gaps.length === 0 ? <p className="text-sm text-muted-foreground">No gaps found.</p> : null}
          <ol className="space-y-3">
            {gaps.map((g) => (
              <li key={`${g.skill}-${g.gap_type}`} className="text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{g.skill}</span>
                  <Badge variant="outline" className="font-normal">{humanize(g.gap_type)}</Badge>
                  <span className="text-xs text-muted-foreground">{humanize(g.priority)} priority</span>
                </div>
                {g.why_it_matters ? <p className="mt-0.5 text-muted-foreground">{g.why_it_matters}</p> : null}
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
                  <Badge variant="outline" className="font-normal">{humanize(r.category)}</Badge>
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
        <ul className="grid gap-2 sm:grid-cols-2">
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
    <details className="rounded-lg border p-4 text-sm">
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
      <Button asChild variant="ghost" size="sm" className="-ml-2">
        <Link href="/analyses"><ArrowLeft aria-hidden /> Analyses</Link>
      </Button>
      <PageHeader
        title={analysisTitle(a.documents)}
        description={`${resumeLabel(a.documents)} · ${formatDate(a.created_at, true)}`}
        actions={
          <>
            {a.status === "completed" ? (
              <>
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="outline">
                      <Download aria-hidden /> Report <ChevronDown aria-hidden />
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
          <div className="grid gap-6 xl:grid-cols-2">
            <Components a={a} />
            <AtsChecks a={a} />
          </div>
          <Skills a={a} />
          <Narrative a={a} />
          <GapsAndRecommendations a={a} />
          <Reproducibility a={a} />
        </>
      ) : null}
    </div>
  );
}
