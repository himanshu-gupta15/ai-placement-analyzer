"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowRight, BarChart3, Briefcase, FileText, ListChecks, Map, MessagesSquare } from "lucide-react";
import Link from "next/link";

import { EmptyState, ErrorState, LoadingBlock, PageHeader, StatusBadge, formatDate } from "@/components/app/common";
import { TrendChart } from "@/components/charts/charts";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { useMe } from "@/hooks/use-me";
import { dashboard } from "@/lib/api/endpoints";
import { keys } from "@/lib/query";

function Stat({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <Card className="gap-1 py-4">
      <CardContent className="px-4">
        <p className="text-xs text-muted-foreground">{label}</p>
        <p className="mt-1 text-2xl font-semibold">{value}</p>
        {hint ? <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p> : null}
      </CardContent>
    </Card>
  );
}

export function DashboardView() {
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
        title={firstName ? `Hi, ${firstName}` : "Dashboard"}
        description="Your resumes, analyses and practice in one place."
        actions={
          <Button asChild>
            <Link href="/analyses/new">
              New analysis <ArrowRight aria-hidden />
            </Link>
          </Button>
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
                    <Icon className="size-5 text-primary" aria-hidden />
                    <span className="font-medium">{title}</span>
                    <span className="text-sm text-muted-foreground">{text}</span>
                  </Link>
                </li>
              ))}
            </ol>
          </CardContent>
        </Card>
      ) : null}

      <section aria-label="Summary" className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Resumes" value={c.resumes} />
        <Stat label="Job descriptions" value={c.job_descriptions} />
        <Stat
          label="Average match score"
          value={d.average_score === null ? "-" : `${d.average_score}`}
          hint={d.completed_analyses ? `across ${d.completed_analyses} analyses` : "no completed analyses yet"}
        />
        <Stat
          label="Best match score"
          value={d.best_score === null ? "-" : `${d.best_score}`}
          hint="out of 100"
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
          <CardContent className="space-y-4 text-sm">
            <div>
              <div className="flex justify-between">
                <span className="flex items-center gap-2"><Map className="size-4" aria-hidden /> Milestones</span>
                <span className="tabular-nums">{c.milestones_completed} / {c.milestones}</span>
              </div>
              <Progress
                className="mt-2"
                value={d.roadmap_progress === null ? 0 : d.roadmap_progress * 100}
                aria-label="Roadmap milestones completed"
              />
            </div>
            <div className="flex justify-between">
              <span className="flex items-center gap-2"><ListChecks className="size-4" aria-hidden /> Questions practised</span>
              <span className="tabular-nums">{c.questions_practised} / {c.questions}</span>
            </div>
            <div className="flex justify-between">
              <span className="flex items-center gap-2"><MessagesSquare className="size-4" aria-hidden /> Mock interviews</span>
              <span className="tabular-nums">{c.interviews_completed}</span>
            </div>
            <Button asChild variant="outline" className="w-full">
              <Link href="/interviews/new">Start a mock interview</Link>
            </Button>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Recent analyses</CardTitle>
        </CardHeader>
        <CardContent>
          {d.recent_analyses.length === 0 ? (
            <EmptyState
              icon={BarChart3}
              title="No analyses yet"
              description="Compare a resume with a job description to see your match."
              action={<Button asChild><Link href="/analyses/new">Run your first analysis</Link></Button>}
            />
          ) : (
            <ul className="divide-y">
              {d.recent_analyses.map((a) => (
                <li key={a.id}>
                  <Link href={`/analyses/${a.id}`} className="flex items-center gap-3 py-3 hover:bg-muted/50">
                    <div className="min-w-0 flex-1">
                      <p className="truncate font-medium">
                        {a.job_title ?? "Job description"}
                        {a.company_name ? <span className="text-muted-foreground"> · {a.company_name}</span> : null}
                      </p>
                      <p className="truncate text-xs text-muted-foreground">
                        {a.resume_title ?? "Resume"} · {formatDate(a.created_at)}
                      </p>
                    </div>
                    {a.status === "completed" && a.overall_score !== null ? (
                      <span className="text-lg font-semibold tabular-nums">{Math.round(a.overall_score)}</span>
                    ) : (
                      <StatusBadge status={a.status} />
                    )}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
