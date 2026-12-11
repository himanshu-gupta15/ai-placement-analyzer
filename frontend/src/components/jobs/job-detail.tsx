"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, BarChart3, Loader2, Plus, RotateCcw, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { use, useState } from "react";
import { toast } from "sonner";

import {
  ConfirmButton,
  ErrorState,
  LoadingBlock,
  PageHeader,
  StatusBadge,
  formatDate,
  humanize,
} from "@/components/app/common";
import { jobTitle } from "@/components/jobs/jobs-view";
import { isBusy } from "@/components/resumes/resumes-view";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { jobs } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import type {
  ExperienceLevel,
  JobDetail,
  JobRequirementResponse,
  RequirementCategory,
  RequirementInput,
} from "@/lib/api/types";
import { keys } from "@/lib/query";

export const CATEGORIES: { value: RequirementCategory; label: string }[] = [
  { value: "required_skill", label: "Required skill" },
  { value: "preferred_skill", label: "Preferred skill" },
  { value: "tool", label: "Tool" },
  { value: "soft_skill", label: "Soft skill" },
  { value: "experience", label: "Experience" },
  { value: "education", label: "Education" },
  { value: "responsibility", label: "Responsibility" },
];
const LEVELS: ExperienceLevel[] = ["unspecified", "intern", "entry", "mid", "senior", "lead"];
const MAX_REQUIREMENTS = 300;

interface Draft extends RequirementInput {
  key: string;
}

let draftCounter = 0;
const newKey = () => `new-${++draftCounter}`;

export function toDrafts(reqs: JobRequirementResponse[]): Draft[] {
  return [...reqs]
    .sort((a, b) => a.order_index - b.order_index)
    .map((r) => ({ key: r.id, id: r.id, category: r.category, text: r.text, min_years: r.min_years }));
}

/** Compares drafts by content only (the React key is not part of a requirement). */
function fingerprint(drafts: Draft[]): string {
  return JSON.stringify(drafts.map((d) => [d.id ?? null, d.category, d.text, d.min_years ?? null]));
}

/** Validates drafts the way the API does; returns a message or null. */
export function validateDrafts(drafts: Draft[]): string | null {
  if (drafts.length > MAX_REQUIREMENTS) return `At most ${MAX_REQUIREMENTS} requirements.`;
  for (const d of drafts) {
    const text = d.text.trim();
    if (!text) return "Requirements can't be empty.";
    if (text.length > 1000) return "Each requirement must be under 1,000 characters.";
    if (d.min_years != null && (d.min_years < 0 || d.min_years > 50)) {
      return "Years must be between 0 and 50.";
    }
  }
  return null;
}

function RequirementsEditor({ job }: { job: JobDetail }) {
  const queryClient = useQueryClient();
  const [drafts, setDrafts] = useState<Draft[]>(() => toDrafts(job.requirements));
  const [error, setError] = useState<string | null>(null);
  const evidence = new Map(job.requirements.map((r) => [r.id, r]));
  const dirty = fingerprint(drafts) !== fingerprint(toDrafts(job.requirements));

  const save = useMutation({
    mutationFn: () =>
      jobs.replaceRequirements(
        job.id,
        drafts.map((d) => ({
          id: d.id ?? null,
          category: d.category,
          text: d.text.trim(),
          min_years: d.min_years ?? null,
        })),
      ),
    onSuccess: (data) => {
      queryClient.setQueryData(keys.job(job.id), data);
      setDrafts(toDrafts(data.requirements));
      toast.success("Requirements saved. New analyses will use them.");
    },
    onError: (err) => setError(errorMessage(err)),
  });

  const patch = (key: string, change: Partial<Draft>) =>
    setDrafts((all) => all.map((d) => (d.key === key ? { ...d, ...change } : d)));

  return (
    <Card>
      <CardHeader>
        <CardTitle>Requirements</CardTitle>
        <CardDescription>
          Extracted from the posting. Fix anything we got wrong; analyses score against this list.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {drafts.length === 0 ? (
          <p className="text-sm text-muted-foreground">No requirements yet. Add the ones that matter.</p>
        ) : null}
        <ul className="space-y-3">
          {drafts.map((d, i) => {
            const original = d.id ? evidence.get(d.id) : undefined;
            return (
              <li key={d.key} className="rounded-lg border p-3">
                <div className="grid gap-2 sm:grid-cols-[10rem_1fr_6rem_auto] sm:items-start">
                  <Select value={d.category} onValueChange={(v) => patch(d.key, { category: v as RequirementCategory })}>
                    <SelectTrigger aria-label={`Category for requirement ${i + 1}`} className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {CATEGORIES.map((c) => (
                        <SelectItem key={c.value} value={c.value}>{c.label}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <Input
                    aria-label={`Requirement ${i + 1}`}
                    value={d.text}
                    maxLength={1000}
                    onChange={(e) => patch(d.key, { text: e.target.value })}
                  />
                  <Input
                    type="number"
                    min={0}
                    max={50}
                    aria-label={`Minimum years for requirement ${i + 1}`}
                    placeholder="Years"
                    value={d.min_years ?? ""}
                    onChange={(e) =>
                      patch(d.key, { min_years: e.target.value === "" ? null : Number(e.target.value) })
                    }
                  />
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={`Remove requirement ${i + 1}`}
                    onClick={() => setDrafts((all) => all.filter((x) => x.key !== d.key))}
                  >
                    <X aria-hidden />
                  </Button>
                </div>
                {original ? (
                  <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <Badge variant="outline">{humanize(original.source)}</Badge>
                    {original.normalized_skill ? <span>Matches as “{original.normalized_skill}”</span> : null}
                    {original.evidence?.quote ? (
                      <q className="italic">{original.evidence.quote}</q>
                    ) : null}
                  </div>
                ) : null}
              </li>
            );
          })}
        </ul>
        {error ? (
          <Alert variant="destructive" role="alert">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : null}
        <div className="flex flex-wrap gap-2">
          <Button
            variant="outline"
            disabled={drafts.length >= MAX_REQUIREMENTS}
            onClick={() =>
              setDrafts((all) => [...all, { key: newKey(), category: "required_skill", text: "", min_years: null }])
            }
          >
            <Plus aria-hidden /> Add requirement
          </Button>
          <Button
            disabled={!dirty || save.isPending}
            onClick={() => {
              const problem = validateDrafts(drafts);
              setError(problem);
              if (!problem) save.mutate();
            }}
          >
            {save.isPending ? <Loader2 className="animate-spin" aria-hidden /> : null}
            Save requirements
          </Button>
          {dirty ? (
            <Button variant="ghost" onClick={() => { setDrafts(toDrafts(job.requirements)); setError(null); }}>
              Discard changes
            </Button>
          ) : null}
        </div>
      </CardContent>
    </Card>
  );
}

function MetadataCard({ job }: { job: JobDetail }) {
  const queryClient = useQueryClient();
  const [values, setValues] = useState({
    title: job.title ?? "",
    company_name: job.company_name ?? "",
    location: job.location ?? "",
    experience_level: job.experience_level,
  });
  const save = useMutation({
    mutationFn: () =>
      jobs.update(job.id, {
        title: values.title.trim() || null,
        company_name: values.company_name.trim() || null,
        location: values.location.trim() || null,
        experience_level: values.experience_level,
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(keys.job(job.id), data);
      queryClient.invalidateQueries({ queryKey: ["jobs"] });
      toast.success("Details saved.");
    },
    onError: (err) => toast.error(errorMessage(err)),
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Details</CardTitle>
        {job.seniority_inferred ? (
          <CardDescription>Seniority inferred from the posting: {humanize(job.seniority_inferred)}.</CardDescription>
        ) : null}
      </CardHeader>
      <CardContent>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          {(["title", "company_name", "location"] as const).map((field) => (
            <div key={field} className="space-y-1.5">
              <Label htmlFor={`job-${field}`}>{humanize(field)}</Label>
              <Input
                id={`job-${field}`}
                maxLength={200}
                value={values[field]}
                onChange={(e) => setValues((v) => ({ ...v, [field]: e.target.value }))}
              />
            </div>
          ))}
          <div className="space-y-1.5">
            <Label htmlFor="job-level">Experience level</Label>
            <Select
              value={values.experience_level}
              onValueChange={(v) => setValues((s) => ({ ...s, experience_level: v as ExperienceLevel }))}
            >
              <SelectTrigger id="job-level" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {LEVELS.map((l) => (
                  <SelectItem key={l} value={l}>{humanize(l)}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <Button type="submit" disabled={save.isPending}>Save details</Button>
        </form>
      </CardContent>
    </Card>
  );
}

export function JobDetailView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const router = useRouter();
  const queryClient = useQueryClient();
  const job = useQuery({
    queryKey: keys.job(id),
    queryFn: () => jobs.get(id),
    refetchInterval: (q) => (isBusy(q.state.data?.processing.status) ? 2000 : false),
  });

  if (job.isError) return <ErrorState error={job.error} onRetry={() => job.refetch()} />;
  if (!job.data) return <LoadingBlock rows={4} />;
  const j = job.data;
  const p = j.processing;

  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2">
        <Link href="/jobs"><ArrowLeft aria-hidden /> Job descriptions</Link>
      </Button>
      <PageHeader
        title={jobTitle(j)}
        description={
          <span className="inline-flex flex-wrap items-center gap-2">
            <StatusBadge status={p.status} />
            Added {formatDate(j.created_at)} · {j.source === "file" ? j.original_filename : "pasted text"}
          </span>
        }
        actions={
          <>
            {p.status === "completed" ? (
              <Button asChild>
                <Link href={`/analyses/new?job_description_id=${j.id}`}>
                  <BarChart3 aria-hidden /> Analyze against a resume
                </Link>
              </Button>
            ) : null}
            <ConfirmButton
              title="Delete this job description?"
              description="Its text, requirements and search index are deleted permanently."
              onConfirm={async () => {
                try {
                  await jobs.remove(j.id);
                  await queryClient.invalidateQueries({ queryKey: ["jobs"] });
                  toast.success("Job description deleted.");
                  router.push("/jobs");
                } catch (err) {
                  toast.error(errorMessage(err));
                }
              }}
            >
              <Trash2 aria-hidden /> Delete
            </ConfirmButton>
          </>
        }
      />

      {isBusy(p.status) ? (
        <Alert role="status">
          <Loader2 className="animate-spin" aria-hidden />
          <AlertTitle>Extracting requirements…</AlertTitle>
          <AlertDescription>
            {p.processing_stage ? humanize(p.processing_stage) : "Queued"}. This usually takes a few seconds.
          </AlertDescription>
        </Alert>
      ) : null}
      {p.status === "failed" ? (
        <Alert variant="destructive">
          <AlertTitle>We couldn&apos;t process this posting</AlertTitle>
          <AlertDescription className="space-y-2">
            <p>{p.error_message ?? "Processing failed."}</p>
            {p.retryable ? (
              <Button
                variant="outline"
                size="sm"
                onClick={() =>
                  jobs.retry(j.id).then(
                    () => queryClient.invalidateQueries({ queryKey: keys.job(j.id) }),
                    (err) => toast.error(errorMessage(err)),
                  )
                }
              >
                <RotateCcw aria-hidden /> Retry
              </Button>
            ) : null}
          </AlertDescription>
        </Alert>
      ) : null}

      {p.status === "completed" ? (
        <div className="grid gap-6 lg:grid-cols-3">
          <div className="lg:col-span-2">
            <RequirementsEditor key={j.requirements_revision} job={j} />
          </div>
          <div className="space-y-6">
            <MetadataCard key={j.updated_at} job={j} />
            {j.normalized_text ? (
              <Card>
                <CardHeader>
                  <CardTitle>Original text</CardTitle>
                </CardHeader>
                <CardContent>
                  <details>
                    <summary className="cursor-pointer text-sm">Show the posting</summary>
                    <p className="mt-2 max-h-96 overflow-auto text-sm whitespace-pre-wrap text-muted-foreground">
                      {j.normalized_text}
                    </p>
                  </details>
                </CardContent>
              </Card>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
