"use client";

import { useQuery } from "@tanstack/react-query";
import { GitCompare, Mic, Plus } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import {
  EmptyState,
  ErrorState,
  LoadingBlock,
  PageHeader,
  Pagination,
  StatusBadge,
  formatDate,
  humanize,
} from "@/components/app/common";
import { HBarChart, TrendChart } from "@/components/charts/charts";
import { SCORE_MAX, criteriaBars } from "@/components/interviews/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { interviews } from "@/lib/api/endpoints";
import { keys } from "@/lib/query";

const MAX_COMPARE = 5;

function Analytics() {
  const analytics = useQuery({ queryKey: keys.analytics, queryFn: interviews.analytics });
  if (analytics.isError) return <ErrorState error={analytics.error} onRetry={() => analytics.refetch()} />;
  if (!analytics.data) return <LoadingBlock rows={2} />;
  const a = analytics.data;
  if (!a.sessions_completed) return null;
  const timeline = a.timeline
    .filter((t) => typeof t.overall === "number")
    .map((t) => ({
      x: formatDate(typeof t.completed_at === "string" ? t.completed_at : null),
      y: t.overall as number,
      title: typeof t.target_role === "string" ? t.target_role : undefined,
    }));
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle>Average score per session</CardTitle>
          <CardDescription>
            {a.sessions_completed} sessions · {a.answers_evaluated} answers evaluated
            {a.overall !== null ? ` · overall ${a.overall}/${SCORE_MAX}` : ""}
            {a.trend !== null ? ` · recent trend ${a.trend > 0 ? "+" : ""}${a.trend}` : ""}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {timeline.length >= 2 ? (
            <TrendChart data={timeline} max={SCORE_MAX} ariaLabel="Average answer score of each completed session, out of 10" />
          ) : (
            <p className="text-sm text-muted-foreground">Complete one more session to see a trend.</p>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>By criterion</CardTitle>
          <CardDescription>Average across all evaluated answers, out of {SCORE_MAX}.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <HBarChart data={criteriaBars(a.criteria)} max={SCORE_MAX} ariaLabel="Average score for each rubric criterion, out of 10" />
          {a.frequently_missed_concepts.length ? (
            <div>
              <p className="mb-1 text-xs font-medium text-muted-foreground uppercase">Often missed</p>
              <div className="flex flex-wrap gap-1">
                {a.frequently_missed_concepts.map((c) => <Badge key={c} variant="outline" className="font-normal">{c}</Badge>)}
              </div>
            </div>
          ) : null}
          <p className="text-xs text-muted-foreground">{a.disclaimer}</p>
        </CardContent>
      </Card>
    </div>
  );
}

export function InterviewHistoryView() {
  const router = useRouter();
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<string[]>([]);
  const list = useQuery({
    queryKey: keys.sessionsList({ page }),
    queryFn: () => interviews.sessions({ page }),
  });

  return (
    <div className="space-y-6">
      <PageHeader
        title="Mock interviews"
        description="Answer one question at a time and get rubric-based feedback with follow-ups."
        actions={
          <>
            <Button
              variant="outline"
              disabled={selected.length < 2}
              onClick={() => router.push(`/interviews/compare?${selected.map((id) => `ids=${id}`).join("&")}`)}
            >
              <GitCompare aria-hidden /> Compare{selected.length ? ` (${selected.length})` : ""}
            </Button>
            <Button asChild>
              <Link href="/interviews/new"><Plus aria-hidden /> New interview</Link>
            </Button>
          </>
        }
      />
      <Analytics />
      <Card>
        <CardHeader><CardTitle>History</CardTitle></CardHeader>
        <CardContent>
          {list.isError ? (
            <ErrorState error={list.error} onRetry={() => list.refetch()} />
          ) : !list.data ? (
            <LoadingBlock />
          ) : list.data.items.length === 0 ? (
            <EmptyState icon={Mic} title="No interviews yet" description="Start a practice interview to see feedback here." />
          ) : (
            <>
              <ul className="divide-y">
                {list.data.items.map((s) => (
                  <li key={s.id} className="flex items-center gap-3 py-3">
                    <Checkbox
                      aria-label={`Select interview for ${s.target_role} to compare`}
                      disabled={s.status !== "completed"}
                      checked={selected.includes(s.id)}
                      onCheckedChange={(on) =>
                        setSelected((all) => (on === true ? [...all, s.id].slice(-MAX_COMPARE) : all.filter((x) => x !== s.id)))
                      }
                    />
                    <div className="min-w-0 flex-1">
                      <Link href={`/interviews/${s.id}`} className="block truncate font-medium hover:underline">{s.target_role}</Link>
                      <p className="truncate text-xs text-muted-foreground">
                        {s.category ? humanize(s.category) : "Mixed"} · {humanize(s.difficulty)} · {formatDate(s.created_at, true)}
                      </p>
                    </div>
                    {s.status === "completed" && s.overall !== null ? (
                      <span className="text-right">
                        <span className="block text-lg font-semibold tabular-nums">{s.overall}</span>
                        <span className="block text-[11px] text-muted-foreground">/ {SCORE_MAX}</span>
                      </span>
                    ) : (
                      <StatusBadge status={s.status} />
                    )}
                  </li>
                ))}
              </ul>
              <Pagination page={page} pageSize={list.data.page_size} total={list.data.total} onPage={setPage} />
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
