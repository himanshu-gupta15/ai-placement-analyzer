"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { LoadingBlock, PageHeader } from "@/components/app/common";
import { newIdempotencyKey } from "@/components/analyses/shared";
import { jobTitle } from "@/components/jobs/jobs-view";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { analyses, jobs, resumes } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";

const PICKER_PAGE = 100;

export function NewAnalysisView() {
  const router = useRouter();
  const search = useSearchParams();
  const queryClient = useQueryClient();
  const [resumeVersionId, setResumeVersionId] = useState(search.get("resume_version_id") ?? "");
  const [jobId, setJobId] = useState(search.get("job_description_id") ?? "");
  const [force, setForce] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // One key per intent: a double-click or network retry can't start two analyses.
  const [idempotencyKey, setIdempotencyKey] = useState(newIdempotencyKey);

  const resumeList = useQuery({
    queryKey: ["resumes", "picker"],
    queryFn: () => resumes.list(1, PICKER_PAGE),
  });
  const jobList = useQuery({
    queryKey: ["jobs", "picker"],
    queryFn: () => jobs.list(undefined, 1, PICKER_PAGE),
  });

  const resumeOptions = (resumeList.data?.items ?? [])
    .filter((r) => r.current_version?.processing.status === "completed")
    .map((r) => ({ id: r.current_version!.id, label: `${r.title} (v${r.current_version!.version_number})` }));
  const preselected = search.get("resume_version_id");
  if (preselected && !resumeOptions.some((o) => o.id === preselected)) {
    resumeOptions.unshift({ id: preselected, label: "The version you selected" });
  }
  const jobOptions = (jobList.data?.items ?? [])
    .filter((j) => j.processing.status === "completed")
    .map((j) => ({ id: j.id, label: jobTitle(j) }));

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!resumeVersionId || !jobId) {
      setError("Choose a resume and a job description.");
      return;
    }
    setError(null);
    setBusy(true);
    try {
      const result = await analyses.create(
        { resume_version_id: resumeVersionId, job_description_id: jobId, force },
        idempotencyKey,
      );
      await queryClient.invalidateQueries({ queryKey: ["analyses"] });
      await queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      if (result.reused) {
        toast.info("You already analysed these documents; showing that result. Tick “run fresh” to start a new one.");
      }
      router.push(`/analyses/${result.id}`);
    } catch (err) {
      setError(errorMessage(err));
      setIdempotencyKey(newIdempotencyKey());
    } finally {
      setBusy(false);
    }
  };

  const loading = resumeList.isPending || jobList.isPending;

  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2">
        <Link href="/analyses"><ArrowLeft aria-hidden /> Analyses</Link>
      </Button>
      <PageHeader title="New analysis" />
      <Card className="max-w-2xl">
        <CardHeader>
          <CardTitle>What should we compare?</CardTitle>
          <CardDescription>
            The score is calculated by fixed rules from the evidence we find, so the same documents always
            score the same. AI only writes the explanation.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {loading ? (
            <LoadingBlock rows={2} />
          ) : (
            <form onSubmit={submit} className="space-y-5" noValidate>
              <div className="space-y-2">
                <Label htmlFor="pick-resume">Resume</Label>
                <Select value={resumeVersionId} onValueChange={setResumeVersionId}>
                  <SelectTrigger id="pick-resume" className="w-full">
                    <SelectValue placeholder={resumeOptions.length ? "Choose a resume" : "No processed resumes yet"} />
                  </SelectTrigger>
                  <SelectContent>
                    {resumeOptions.map((o) => (
                      <SelectItem key={o.id} value={o.id}>{o.label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {resumeOptions.length === 0 ? (
                  <p className="text-sm text-muted-foreground">
                    <Link className="underline" href="/resumes">Upload a resume</Link> first.
                  </p>
                ) : null}
              </div>
              <div className="space-y-2">
                <Label htmlFor="pick-job">Job description</Label>
                <Select value={jobId} onValueChange={setJobId}>
                  <SelectTrigger id="pick-job" className="w-full">
                    <SelectValue placeholder={jobOptions.length ? "Choose a job description" : "No job descriptions yet"} />
                  </SelectTrigger>
                  <SelectContent>
                    {jobOptions.map((o) => (
                      <SelectItem key={o.id} value={o.id}>{o.label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {jobOptions.length === 0 ? (
                  <p className="text-sm text-muted-foreground">
                    <Link className="underline" href="/jobs/new">Add a job description</Link> first.
                  </p>
                ) : null}
              </div>
              <div className="flex items-start gap-2">
                <Checkbox id="force" checked={force} onCheckedChange={(v) => setForce(v === true)} />
                <Label htmlFor="force" className="leading-snug font-normal">
                  Run fresh even if I&apos;ve already analysed these exact documents
                </Label>
              </div>
              {error ? (
                <Alert variant="destructive" role="alert">
                  <AlertDescription>{error}</AlertDescription>
                </Alert>
              ) : null}
              <Button type="submit" disabled={busy || !resumeVersionId || !jobId}>
                {busy ? <Loader2 className="animate-spin" aria-hidden /> : null}
                Start analysis
              </Button>
            </form>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
