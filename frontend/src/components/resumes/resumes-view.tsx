"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, Trash2 } from "lucide-react";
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
  StatusBadge,
  formatBytes,
  formatDate,
} from "@/components/app/common";
import { Dropzone, checkFile } from "@/components/app/dropzone";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import { resumes } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import type { ResumeSummary } from "@/lib/api/types";
import { keys } from "@/lib/query";

const BUSY = new Set(["uploaded", "pending", "processing"]);

export function isBusy(status: string | undefined | null): boolean {
  return Boolean(status && BUSY.has(status));
}

export function UploadCard({ onUploaded }: { onUploaded?: (resumeId: string) => void }) {
  const queryClient = useQueryClient();
  const [title, setTitle] = useState("");
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const start = async (file: File) => {
    const problem = checkFile(file);
    if (problem) {
      setError(problem);
      return;
    }
    setError(null);
    setProgress(0);
    try {
      const result = await resumes.upload(file, title.trim() || undefined, setProgress);
      toast.success("Uploaded. We're reading your resume now.");
      setTitle("");
      await queryClient.invalidateQueries({ queryKey: ["resumes"] });
      await queryClient.invalidateQueries({ queryKey: keys.dashboard });
      onUploaded?.(result.resume_id);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setProgress(null);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Upload a resume</CardTitle>
        <CardDescription>
          Your file is private to your account. You can delete it, and everything derived from it,
          at any time.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-2">
          <Label htmlFor="resume-title">Title (optional)</Label>
          <Input
            id="resume-title"
            placeholder="e.g. Backend resume 2026"
            maxLength={200}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            disabled={progress !== null}
          />
        </div>
        <Dropzone onFile={start} disabled={progress !== null} />
        {progress !== null ? (
          <div role="status" aria-live="polite" className="space-y-1">
            <Progress value={Math.round(progress * 100)} aria-label="Upload progress" />
            <p className="text-xs text-muted-foreground">
              {progress < 1 ? `Uploading… ${Math.round(progress * 100)}%` : "Checking the file…"}
            </p>
          </div>
        ) : null}
        {error ? (
          <Alert variant="destructive" role="alert">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : null}
      </CardContent>
    </Card>
  );
}

function ResumeRow({ resume }: { resume: ResumeSummary }) {
  const queryClient = useQueryClient();
  const remove = useMutation({
    mutationFn: () => resumes.remove(resume.id),
    onSuccess: async () => {
      toast.success("Resume deleted.");
      await queryClient.invalidateQueries({ queryKey: ["resumes"] });
      await queryClient.invalidateQueries({ queryKey: keys.dashboard });
    },
    onError: (err) => toast.error(errorMessage(err)),
  });
  const v = resume.current_version;
  return (
    <li className="flex items-center gap-3 py-3">
      <FileText className="size-5 shrink-0 text-muted-foreground" aria-hidden />
      <div className="min-w-0 flex-1">
        <Link href={`/resumes/${resume.id}`} className="block truncate font-medium hover:underline">
          {resume.title}
        </Link>
        <p className="truncate text-xs text-muted-foreground">
          {v ? `${v.original_filename} · ${formatBytes(v.file_size)} · ` : ""}
          {resume.version_count} version{resume.version_count === 1 ? "" : "s"} · updated{" "}
          {formatDate(resume.updated_at)}
        </p>
      </div>
      {v ? <StatusBadge status={v.processing.status} /> : null}
      <ConfirmButton
        title="Delete this resume?"
        description="All versions, the stored files, extracted data and search index are deleted permanently. Analyses that use it must be deleted first."
        onConfirm={() => remove.mutateAsync()}
        variant="ghost"
        size="icon-sm"
      >
        <Trash2 aria-hidden />
        <span className="sr-only">Delete {resume.title}</span>
      </ConfirmButton>
    </li>
  );
}

export function ResumesView() {
  const [page, setPage] = useState(1);
  const list = useQuery({
    queryKey: keys.resumes(page),
    queryFn: () => resumes.list(page),
    refetchInterval: (query) =>
      query.state.data?.items.some((r) => isBusy(r.current_version?.processing.status)) ? 2000 : false,
  });

  return (
    <div className="space-y-6">
      <PageHeader
        title="Resumes"
        description="Upload a resume; we extract its sections, skills and evidence so analyses can cite it."
      />
      <UploadCard />
      <Card>
        <CardHeader>
          <CardTitle>Your resumes</CardTitle>
        </CardHeader>
        <CardContent>
          {list.isError ? (
            <ErrorState error={list.error} onRetry={() => list.refetch()} />
          ) : !list.data ? (
            <LoadingBlock />
          ) : list.data.items.length === 0 ? (
            <EmptyState icon={FileText} title="No resumes yet" description="Upload one above to get started." />
          ) : (
            <>
              <ul className="divide-y">
                {list.data.items.map((r) => (
                  <ResumeRow key={r.id} resume={r} />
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
