"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowRight, BarChart3, Briefcase, FileText } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { BandBadge } from "@/components/analyses/band-badge";
import { scoreBand } from "@/components/analyses/shared";
import { EmptyState, ErrorState, LoadingBlock, PageHeader, StatusBadge, formatDate } from "@/components/app/common";
import { TrendChart } from "@/components/charts/charts";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { useMe } from "@/hooks/use-me";
import { dashboard } from "@/lib/api/endpoints";
import { keys } from "@/lib/query";

function Stat({ label, value, outOf, hint }: { label: string; value: string | number; outOf?: number; hint: string }) {
  return (
    <div className="bg-card px-5.5 py-5">
      <p className="label-caps">{label}</p>
      <p className="mt-2.5 text-3xl font-semibold tracking-[-0.02em] tabular-nums">
        {value}
        {outOf ? <span className="text-[15px] font-medium text-muted-foreground">/{outOf}</span> : null}
      </p>
      <p className="mt-0.5 text-[12.5px] text-muted-foreground">{hint}</p>
    </div>
  );
}

function PracticeMeter({ label, done, total }: { label: string; done: number; total: number }) {
  return (
    <div>
      <div className="flex justify-between text-[13.5px]">
        <span>{label}</span>
        <span className="font-mono text-[12.5px] tabular-nums">{done} / {total}</span>
      </div>
      <Progress className="mt-2" value={total ? (done / total) * 100 : 0} aria-label={label} />
    </div>
  );
}

function greeting(hour: number): string {
  if (hour < 5) return "Hello";
  if (hour < 12) return "Good morning";
  return hour < 17 ? "Good afternoon" : "Good evening";
}

const todayFormat = new Intl.DateTimeFormat(undefined, { weekday: "long", day: "numeric", month: "long" });

export function DashboardView() {
  const [now] = useState(() => new Date());
  const me = useMe();
  const summary = useQuery({ queryKey: keys.dashboard, queryFn: dashboard.summary });
  const firstName = me.data?.full_name.split(" ")[0];

  if (summary.isError) return <ErrorState error={summary.error} onRetry={() => summary.refetch()} />;
  if (!summary.data) return <LoadingBlock rows={4} />;
  const d = summary.data;
  const c = d.counts;
  const isNew = c.resumes === 0 && c.job_descriptions === 0 && c.analyses === 0;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={todayFormat.format(now)}
        title={firstName ? `${greeting(now.getHours())}, ${firstName}` : "Dashboard"}
        description="Your resumes, analyses and practice in one place."
        actions={
          <>
            <Button asChild variant="outline">
              <Link href="/resumes">Upload resume</Link>
            </Button>
            <Button asChild>
              <Link href="/analyses/new">
                New analysis <ArrowRight aria-hidden />
              </Link>
            </Button>
          </>
        }
      />

      {isNew ? (
        <Card>
          <CardHeader>
            <CardTitle>Get started in three steps</CardTitle>
            <CardDescription>Everything below fills in from your own documents.</CardDescription>
          </CardHeader>
          <CardContent>
            <ol className="grid gap-3 sm:grid-cols-3">
              {[
                { href: "/resumes", icon: FileText, title: "1. Upload your resume", text: "PDF or DOCX." },
                { href: "/jobs/new", icon: Briefcase, title: "2. Add a job description", text: "Paste it or upload a file." },
                { href: "/analyses/new", icon: BarChart3, title: "3. Run an analysis", text: "See evidence, gaps and a score." },
              ].map(({ href, icon: Icon, title, text }) => (
                <li key={href}>
                  <Link href={href} className="flex h-full flex-col gap-1 rounded-lg border p-4 transition-colors hover:bg-muted">
                    <Icon className="size-5 text-brand" aria-hidden />
                    <span className="font-medium">{title}</span>
                    <span className="text-sm text-muted-foreground">{text}</span>
                  </Link>
                </li>
              ))}
            </ol>
          </CardContent>
        </Card>
      ) : null}

      {/* One card; the 1px gaps over the border colour draw the dividers at every width. */}
      <section
        aria-label="Summary"
        className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border bg-border shadow-[0_1px_2px_rgb(9_9_11/0.04)] md:grid-cols-4"
      >
        <Stat label="Resumes" value={c.resumes} hint={c.resumes ? "uploaded" : "none yet"} />
        <Stat label="Job descriptions" value={c.job_descriptions} hint={c.job_descriptions ? "saved" : "none yet"} />
        <Stat
          label="Average match"
          value={d.average_score === null ? "-" : Math.round(d.average_score)}
          outOf={d.average_score === null ? undefined : 100}
          hint={
            d.completed_analyses
              ? `across ${d.completed_analyses} ${d.completed_analyses === 1 ? "analysis" : "analyses"}`
              : "no completed analyses yet"
          }
        />
        <Stat
          label="Best match"
          value={d.best_score === null ? "-" : Math.round(d.best_score)}
          outOf={d.best_score === null ? undefined : 100}
          hint={d.best_score === null ? "no completed analyses yet" : scoreBand(d.best_score).label}
        />
      </section>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Match score over time</CardTitle>
            <CardDescription>Completed analyses, oldest to newest (0–100).</CardDescription>
          </CardHeader>
          <CardContent>
            {d.score_history.length >= 2 ? (
              <TrendChart
                ariaLabel="Match score of each completed analysis over time"
                max={100}
                data={d.score_history.map((p) => ({
                  x: formatDate(p.completed_at),
                  y: Math.round(p.overall_score * 10) / 10,
                  title: formatDate(p.completed_at, true),
                }))}
              />
            ) : (
              <p className="py-8 text-center text-sm text-muted-foreground">
                The trend appears after two completed analyses.
              </p>
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Practice</CardTitle>
            <CardDescription>Roadmaps and interview prep.</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-1 flex-col gap-4.5">
            <PracticeMeter label="Roadmap milestones" done={c.milestones_completed} total={c.milestones} />
            <PracticeMeter label="Questions practised" done={c.questions_practised} total={c.questions} />
            <div className="flex justify-between text-[13.5px]">
              <span>Mock interviews completed</span>
              <span className="font-mono text-[12.5px] tabular-nums">{c.interviews_completed}</span>
            </div>
            <Button asChild variant="outline" className="mt-auto w-full">
              <Link href="/interviews/new">Start a mock interview</Link>
            </Button>
          </CardContent>
        </Card>
      </div>

      <Card className="gap-0 py-0">
        <CardHeader className="flex items-center justify-between border-b py-4.5 [.border-b]:pb-4.5">
          <CardTitle>Recent analyses</CardTitle>
          {d.recent_analyses.length ? (
            <Link href="/analyses" className="text-[13px] text-muted-foreground hover:text-brand">
              View all <span aria-hidden>→</span>
            </Link>
          ) : null}
        </CardHeader>
        {d.recent_analyses.length === 0 ? (
          <CardContent className="py-5.5">
            <EmptyState
              icon={BarChart3}
              title="No analyses yet"
              description="Compare a resume with a job description to see your match."
              action={<Button asChild><Link href="/analyses/new">Run your first analysis</Link></Button>}
            />
          </CardContent>
        ) : (
          <ul className="divide-y">
            {d.recent_analyses.map((a) => {
              const score = a.status === "completed" ? a.overall_score : null;
              return (
                <li key={a.id}>
                  <Link
                    href={`/analyses/${a.id}`}
                    className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-2 px-5.5 py-3.5 transition-colors hover:bg-muted/50 sm:grid-cols-[minmax(0,1fr)_10rem_4rem]"
                  >
                    <div className="min-w-0">
                      <p className="truncate font-medium">
                        {a.job_title ?? "Job description"}
                        {a.company_name ? <span className="font-normal text-muted-foreground"> · {a.company_name}</span> : null}
                      </p>
                      <p className="mt-0.5 truncate text-[12.5px] text-muted-foreground">
                        {a.resume_title ?? "Resume"} · {formatDate(a.created_at)}
                      </p>
                    </div>
                    <span className="max-sm:order-last">
                      {score === null ? <StatusBadge status={a.status} /> : <BandBadge score={score} />}
                    </span>
                    <span className="justify-self-end text-xl font-semibold tabular-nums">
                      {score === null ? <span className="text-sm font-normal text-muted-foreground">-</span> : Math.round(score)}
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </Card>
    </div>
  );
}
