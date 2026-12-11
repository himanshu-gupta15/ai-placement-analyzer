"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Minus } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";

import { EmptyState, ErrorState, LoadingBlock, PageHeader, formatDate, humanize } from "@/components/app/common";
import { CRITERIA, SCORE_MAX } from "@/components/interviews/shared";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { interviews } from "@/lib/api/endpoints";

export function CompareSessionsView() {
  const ids = useSearchParams().getAll("ids");
  const compare = useQuery({
    queryKey: ["interviews", "compare", ...ids],
    queryFn: () => interviews.compare(ids),
    enabled: ids.length >= 2,
  });
  const back = (
    <Button asChild variant="ghost" size="sm" className="-ml-2">
      <Link href="/interviews"><ArrowLeft aria-hidden /> Mock interviews</Link>
    </Button>
  );
  if (ids.length < 2) {
    return (
      <div className="space-y-6">
        {back}
        <EmptyState icon={Minus} title="Pick at least two interviews" description="Select 2 to 5 completed interviews in your history." />
      </div>
    );
  }
  if (compare.isError) return <ErrorState error={compare.error} onRetry={() => compare.refetch()} />;
  if (!compare.data) return <LoadingBlock rows={3} />;
  const c = compare.data;
  return (
    <div className="space-y-6">
      {back}
      <PageHeader title="Compare interviews" description={`Average scores out of ${SCORE_MAX}.`} />
      <Card>
        <CardContent className="overflow-x-auto">
          <table className="w-full text-sm">
            <caption className="sr-only">Average criterion scores for each interview</caption>
            <thead className="border-b">
              <tr>
                <th scope="col" />
                {c.sessions.map((s) => (
                  <th key={s.id} scope="col" className="min-w-36 py-2 pr-4 text-left align-bottom font-medium">
                    <Link href={`/interviews/${s.id}`} className="hover:underline">{s.target_role}</Link>
                    <span className="block text-xs font-normal text-muted-foreground">
                      {s.category ? humanize(s.category) : "Mixed"} · {formatDate(s.completed_at ?? s.created_at)}
                    </span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="tabular-nums">
              <tr className="border-b font-semibold">
                <th scope="row" className="py-2 pr-4 text-left">Overall</th>
                {c.sessions.map((s) => <td key={s.id} className="py-2 pr-4">{s.overall ?? "-"}</td>)}
              </tr>
              {CRITERIA.map((crit) => (
                <tr key={crit.key} className="border-b">
                  <th scope="row" className="py-2 pr-4 text-left font-normal">{crit.label}</th>
                  {(c.criteria[crit.key] ?? c.sessions.map(() => null)).map((v, i) => (
                    <td key={i} className="py-2 pr-4">{v ?? <span className="text-muted-foreground">n/a</span>}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>
    </div>
  );
}
