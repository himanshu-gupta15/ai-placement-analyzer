"use client";

import { useQuery } from "@tanstack/react-query";
import { BarChart3, GitCompare, Plus } from "lucide-react";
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
} from "@/components/app/common";
import { analysisTitle, resumeLabel } from "@/components/analyses/shared";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { analyses } from "@/lib/api/endpoints";
import type { AnalysisStatus } from "@/lib/api/types";
import { keys } from "@/lib/query";

const ACTIVE = new Set(["pending", "processing"]);
export const MAX_COMPARE = 5;

export function AnalysesView() {
  const router = useRouter();
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState<AnalysisStatus | "all">("all");
  const [selected, setSelected] = useState<string[]>([]);
  const params = { page, status: status === "all" ? undefined : status };
  const list = useQuery({
    queryKey: keys.analyses(params),
    queryFn: () => analyses.list(params),
    refetchInterval: (q) => (q.state.data?.items.some((a) => ACTIVE.has(a.status)) ? 3000 : false),
  });

  const toggle = (id: string, on: boolean) =>
    setSelected((s) => (on ? [...s, id].slice(-MAX_COMPARE) : s.filter((x) => x !== id)));

  return (
    <div className="space-y-6">
      <PageHeader
        title="Analyses"
        description="Each analysis scores one resume version against one job description, with evidence."
        actions={
          <>
            <Button
              variant="outline"
              disabled={selected.length < 2}
              onClick={() => router.push(`/analyses/compare?${selected.map((id) => `ids=${id}`).join("&")}`)}
            >
              <GitCompare aria-hidden /> Compare{selected.length ? ` (${selected.length})` : ""}
            </Button>
            <Button asChild>
              <Link href="/analyses/new"><Plus aria-hidden /> New analysis</Link>
            </Button>
          </>
        }
      />
      <Card>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Select
              value={status}
              onValueChange={(v) => {
                setStatus(v as AnalysisStatus | "all");
                setPage(1);
              }}
            >
              <SelectTrigger aria-label="Filter by status" className="w-44">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All statuses</SelectItem>
                <SelectItem value="completed">Completed</SelectItem>
                <SelectItem value="processing">Processing</SelectItem>
                <SelectItem value="pending">Queued</SelectItem>
                <SelectItem value="failed">Failed</SelectItem>
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground">Select 2 to {MAX_COMPARE} completed analyses to compare.</p>
          </div>
          {list.isError ? (
            <ErrorState error={list.error} onRetry={() => list.refetch()} />
          ) : !list.data ? (
            <LoadingBlock />
          ) : list.data.items.length === 0 ? (
            <EmptyState
              icon={BarChart3}
              title="No analyses yet"
              description="Pick a resume and a job description to see how well they match."
              action={
                <Button asChild>
                  <Link href="/analyses/new">New analysis</Link>
                </Button>
              }
            />
          ) : (
            <>
              <ul className="divide-y">
                {list.data.items.map((a) => (
                  <li key={a.id} className="flex items-center gap-3 py-3">
                    <Checkbox
                      aria-label={`Select ${analysisTitle(a.documents)} for comparison`}
                      disabled={a.status !== "completed"}
                      checked={selected.includes(a.id)}
                      onCheckedChange={(on) => toggle(a.id, on === true)}
                    />
                    <div className="min-w-0 flex-1">
                      <Link href={`/analyses/${a.id}`} className="block truncate font-medium hover:underline">
                        {analysisTitle(a.documents)}
                      </Link>
                      <p className="truncate text-xs text-muted-foreground">
                        {resumeLabel(a.documents)} · {formatDate(a.created_at, true)}
                      </p>
                    </div>
                    {a.status === "completed" && a.overall_score !== null ? (
                      <span className="text-right">
                        <span className="block text-lg font-semibold tabular-nums">{Math.round(a.overall_score)}</span>
                        <span className="block text-[11px] text-muted-foreground">/ 100</span>
                      </span>
                    ) : (
                      <StatusBadge status={a.status} />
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
