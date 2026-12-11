"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Briefcase, Plus, Search, Trash2 } from "lucide-react";
import Link from "next/link";
import { useDeferredValue, useState } from "react";
import { toast } from "sonner";

import {
  ConfirmButton,
  EmptyState,
  ErrorState,
  LoadingBlock,
  PageHeader,
  Pagination,
  StatusBadge,
  formatDate,
  humanize,
} from "@/components/app/common";
import { isBusy } from "@/components/resumes/resumes-view";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { jobs } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import type { JobSummary } from "@/lib/api/types";
import { keys } from "@/lib/query";

export function jobTitle(job: Pick<JobSummary, "title" | "company_name">): string {
  const title = job.title || "Untitled role";
  return job.company_name ? `${title} · ${job.company_name}` : title;
}

function JobRow({ job }: { job: JobSummary }) {
  const queryClient = useQueryClient();
  return (
    <li className="flex items-center gap-3 py-3">
      <Briefcase className="size-5 shrink-0 text-muted-foreground" aria-hidden />
      <div className="min-w-0 flex-1">
        <Link href={`/jobs/${job.id}`} className="block truncate font-medium hover:underline">
          {jobTitle(job)}
        </Link>
        <p className="truncate text-xs text-muted-foreground">
          {job.source === "file" ? job.original_filename : "Pasted text"}
          {job.experience_level !== "unspecified" ? ` · ${humanize(job.experience_level)}` : ""}
          {job.location ? ` · ${job.location}` : ""} · added {formatDate(job.created_at)}
        </p>
      </div>
      <StatusBadge status={job.processing.status} />
      <ConfirmButton
        title="Delete this job description?"
        description="Its text, requirements and search index are deleted permanently."
        variant="ghost"
        size="icon-sm"
        onConfirm={async () => {
          try {
            await jobs.remove(job.id);
            toast.success("Job description deleted.");
            await queryClient.invalidateQueries({ queryKey: ["jobs"] });
            await queryClient.invalidateQueries({ queryKey: keys.dashboard });
          } catch (err) {
            toast.error(errorMessage(err));
          }
        }}
      >
        <Trash2 aria-hidden />
        <span className="sr-only">Delete {jobTitle(job)}</span>
      </ConfirmButton>
    </li>
  );
}

export function JobsView() {
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const q = useDeferredValue(search.trim());
  const list = useQuery({
    queryKey: keys.jobs(q, page),
    queryFn: () => jobs.list(q || undefined, page),
    refetchInterval: (query) =>
      query.state.data?.items.some((j) => isBusy(j.processing.status)) ? 2000 : false,
  });

  return (
    <div className="space-y-6">
      <PageHeader
        title="Job descriptions"
        description="Paste or upload the roles you're targeting. Requirements are extracted and stay editable."
        actions={
          <Button asChild>
            <Link href="/jobs/new">
              <Plus aria-hidden /> Add job description
            </Link>
          </Button>
        }
      />
      <Card>
        <CardContent className="space-y-4">
          <div className="relative max-w-sm">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <Input
              type="search"
              aria-label="Search job descriptions"
              placeholder="Search by title or company"
              className="pl-8"
              value={search}
              maxLength={200}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
            />
          </div>
          {list.isError ? (
            <ErrorState error={list.error} onRetry={() => list.refetch()} />
          ) : !list.data ? (
            <LoadingBlock />
          ) : list.data.items.length === 0 ? (
            <EmptyState
              icon={Briefcase}
              title={q ? "No matches" : "No job descriptions yet"}
              description={q ? "Try a different search." : "Add the role you're applying for."}
            />
          ) : (
            <>
              <ul className="divide-y">
                {list.data.items.map((j) => (
                  <JobRow key={j.id} job={j} />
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
