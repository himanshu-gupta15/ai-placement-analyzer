"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Map as MapIcon, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import {
  ConfirmButton,
  EmptyState,
  ErrorState,
  LoadingBlock,
  PageHeader,
  Pagination,
  formatDate,
  humanize,
} from "@/components/app/common";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { roadmaps } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import { keys } from "@/lib/query";

export function percent(progress: number | null | undefined): number {
  return progress == null ? 0 : Math.round(progress * 100);
}

export function RoadmapsView() {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const list = useQuery({ queryKey: keys.roadmaps(page), queryFn: () => roadmaps.list(page) });

  return (
    <div className="space-y-6">
      <PageHeader
        title="Learning roadmaps"
        description="Step-by-step plans built from the gaps in an analysis. Tick off milestones as you go."
      />
      <Card>
        <CardContent>
          {list.isError ? (
            <ErrorState error={list.error} onRetry={() => list.refetch()} />
          ) : !list.data ? (
            <LoadingBlock />
          ) : list.data.items.length === 0 ? (
            <EmptyState
              icon={MapIcon}
              title="No roadmaps yet"
              description="Open an analysis, go to its skill gaps and create a roadmap."
              action={
                <Button asChild variant="outline">
                  <Link href="/analyses">Go to analyses</Link>
                </Button>
              }
            />
          ) : (
            <>
              <ul className="divide-y">
                {list.data.items.map((r) => (
                  <li key={r.id} className="flex items-center gap-4 py-3">
                    <div className="min-w-0 flex-1">
                      <Link href={`/roadmaps/${r.id}`} className="block truncate font-medium hover:underline">
                        {r.title}
                      </Link>
                      <p className="truncate text-xs text-muted-foreground">
                        {[r.target_role, r.candidate_level ? `${humanize(r.candidate_level)} level` : null, `updated ${formatDate(r.updated_at)}`]
                          .filter(Boolean)
                          .join(" · ")}
                      </p>
                    </div>
                    <div className="w-36 space-y-1">
                      <Progress value={percent(r.progress)} aria-label={`${r.title} progress`} />
                      <p className="text-right text-xs text-muted-foreground tabular-nums">
                        {r.completed} of {r.total} done
                      </p>
                    </div>
                    <ConfirmButton
                      title="Delete this roadmap?"
                      description="Its milestones and your notes are deleted permanently."
                      variant="ghost"
                      size="icon-sm"
                      onConfirm={async () => {
                        try {
                          await roadmaps.remove(r.id);
                          await queryClient.invalidateQueries({ queryKey: ["roadmaps"] });
                          await queryClient.invalidateQueries({ queryKey: keys.dashboard });
                          toast.success("Roadmap deleted.");
                        } catch (err) {
                          toast.error(errorMessage(err));
                        }
                      }}
                    >
                      <Trash2 aria-hidden />
                      <span className="sr-only">Delete {r.title}</span>
                    </ConfirmButton>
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
