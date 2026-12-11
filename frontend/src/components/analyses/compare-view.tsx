"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Minus } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";

import { EmptyState, ErrorState, LoadingBlock, PageHeader, humanize } from "@/components/app/common";
import { analysisTitle, resumeLabel } from "@/components/analyses/shared";
import { MATCH_STATUS } from "@/components/charts/charts";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { analyses } from "@/lib/api/endpoints";
import { keys } from "@/lib/query";
import { cn } from "@/lib/utils";

function Status({ status }: { status: string | null }) {
  if (!status) {
    return (
      <span className="inline-flex items-center gap-1 text-muted-foreground">
        <Minus className="size-3.5" aria-hidden /> Not asked
      </span>
    );
  }
  const info = MATCH_STATUS[status];
  const Icon = info.icon;
  return (
    <span className="inline-flex items-center gap-1">
      <Icon className={cn("size-3.5", info.textClass)} aria-hidden /> {info.label}
    </span>
  );
}

export function CompareView() {
  const ids = useSearchParams().getAll("ids");
  const compare = useQuery({
    queryKey: keys.compare(ids),
    queryFn: () => analyses.compare(ids),
    enabled: ids.length >= 2,
  });

  const back = (
    <Button asChild variant="ghost" size="sm" className="-ml-2">
      <Link href="/analyses"><ArrowLeft aria-hidden /> Analyses</Link>
    </Button>
  );
  if (ids.length < 2) {
    return (
      <div className="space-y-6">
        {back}
        <EmptyState icon={Minus} title="Pick at least two analyses" description="Select 2 to 5 completed analyses on the Analyses page." />
      </div>
    );
  }
  if (compare.isError) return <ErrorState error={compare.error} onRetry={() => compare.refetch()} />;
  if (!compare.data) return <LoadingBlock rows={4} />;
  const c = compare.data;

  const head = (
    <tr>
      <th scope="col" className="py-2 pr-4 text-left font-medium" />
      {c.analyses.map((a, i) => (
        <th key={a.id} scope="col" className="min-w-40 py-2 pr-4 text-left align-bottom font-medium">
          <Link href={`/analyses/${a.id}`} className="hover:underline">{analysisTitle(c.documents[i])}</Link>
          <span className="block text-xs font-normal text-muted-foreground">{resumeLabel(c.documents[i])}</span>
        </th>
      ))}
    </tr>
  );

  return (
    <div className="space-y-6">
      {back}
      <PageHeader title="Compare analyses" description="Scores are out of 100. The same rules scored every analysis." />
      <Card>
        <CardHeader><CardTitle>Scores</CardTitle></CardHeader>
        <CardContent className="overflow-x-auto">
          <table className="w-full text-sm">
            <caption className="sr-only">Overall and component scores for each analysis</caption>
            <thead className="border-b">{head}</thead>
            <tbody className="tabular-nums">
              <tr className="border-b font-semibold">
                <th scope="row" className="py-2 pr-4 text-left">Overall</th>
                {c.analyses.map((a) => (
                  <td key={a.id} className="py-2 pr-4">{a.overall_score === null ? "-" : Math.round(a.overall_score)}</td>
                ))}
              </tr>
              {c.components.map((comp) => (
                <tr key={comp.key} className="border-b">
                  <th scope="row" className="py-2 pr-4 text-left font-normal">{comp.label}</th>
                  {comp.scores.map((s, i) => (
                    <td key={i} className="py-2 pr-4">{s === null ? <span className="text-muted-foreground">Not assessed</span> : Math.round(s)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Skills</CardTitle></CardHeader>
        <CardContent className="overflow-x-auto">
          <table className="w-full text-sm">
            <caption className="sr-only">Match status of each skill in each analysis</caption>
            <thead className="border-b">{head}</thead>
            <tbody>
              {c.skills.map((s) => (
                <tr key={`${s.skill}-${s.requirement_type}`} className="border-b">
                  <th scope="row" className="py-2 pr-4 text-left font-normal">
                    {s.skill} <span className="text-xs text-muted-foreground">({humanize(s.requirement_type)})</span>
                  </th>
                  {s.statuses.map((st, i) => (
                    <td key={i} className="py-2 pr-4"><Status status={st} /></td>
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
