"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, BarChart3, Download, Pencil, RotateCcw, Trash2 } from "lucide-react";
import Link from "next/link";
import { use, useState } from "react";
import { toast } from "sonner";

import {
  ConfirmButton,
  ErrorState,
  LoadingBlock,
  PageHeader,
  StatusBadge,
  formatBytes,
  formatDate,
  humanize,
} from "@/components/app/common";
import { Dropzone, checkFile } from "@/components/app/dropzone";
import { isBusy } from "@/components/resumes/resumes-view";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Progress } from "@/components/ui/progress";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { resumes } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import type { ResumeVersionDetail, ResumeVersionSummary } from "@/lib/api/types";
import { keys } from "@/lib/query";

type Parsed = Record<string, unknown>;
type Item = Record<string, unknown> & { evidence?: { quote?: string } | null };

function list(parsed: Parsed, key: string): Item[] {
  const value = parsed[key];
  return Array.isArray(value) ? (value as Item[]) : [];
}

function str(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function ExtractedData({ version }: { version: ResumeVersionDetail }) {
  const parsed = (version.parsed ?? {}) as Parsed;
  const skills = list(parsed, "technical_skills");
  const soft = list(parsed, "soft_skills");
  const experience = list(parsed, "experience");
  const projects = list(parsed, "projects");
  const education = list(parsed, "education");
  const certifications = list(parsed, "certifications");
  return (
    <Tabs defaultValue="skills">
      <TabsList className="flex-wrap">
        <TabsTrigger value="skills">Skills ({skills.length})</TabsTrigger>
        <TabsTrigger value="experience">Experience ({experience.length})</TabsTrigger>
        <TabsTrigger value="projects">Projects ({projects.length})</TabsTrigger>
        <TabsTrigger value="education">Education ({education.length})</TabsTrigger>
        <TabsTrigger value="sections">Sections ({version.sections.length})</TabsTrigger>
      </TabsList>
      <TabsContent value="skills" className="space-y-4 pt-2">
        <div className="flex flex-wrap gap-2">
          {skills.length === 0 ? <p className="text-sm text-muted-foreground">No technical skills found.</p> : null}
          {skills.map((s, i) => (
            <Badge key={i} variant="secondary" title={s.evidence?.quote ?? undefined}>
              {str(s.name)}
            </Badge>
          ))}
        </div>
        {soft.length ? (
          <div>
            <h3 className="mb-2 text-sm font-medium">Soft skills</h3>
            <div className="flex flex-wrap gap-2">
              {soft.map((s, i) => (
                <Badge key={i} variant="outline">{str(s.name)}</Badge>
              ))}
            </div>
          </div>
        ) : null}
        {certifications.length ? (
          <div>
            <h3 className="mb-2 text-sm font-medium">Certifications</h3>
            <ul className="list-disc pl-5 text-sm">
              {certifications.map((c, i) => <li key={i}>{str(c.name)}</li>)}
            </ul>
          </div>
        ) : null}
      </TabsContent>
      <TabsContent value="experience" className="space-y-3 pt-2">
        {experience.length === 0 ? <p className="text-sm text-muted-foreground">No experience entries found.</p> : null}
        {experience.map((e, i) => (
          <div key={i} className="rounded-lg border p-3">
            <p className="font-medium">
              {str(e.title) || "Role"}
              {e.organization ? <span className="text-muted-foreground"> · {str(e.organization)}</span> : null}
            </p>
            <p className="text-xs text-muted-foreground">
              {[str(e.start_date), str(e.end_date)].filter(Boolean).join(" – ")}
            </p>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">
              {(Array.isArray(e.responsibilities) ? (e.responsibilities as Item[]) : []).map((r, j) => (
                <li key={j}>{str(r.text) || r.evidence?.quote}</li>
              ))}
            </ul>
          </div>
        ))}
      </TabsContent>
      <TabsContent value="projects" className="space-y-3 pt-2">
        {projects.length === 0 ? <p className="text-sm text-muted-foreground">No projects found.</p> : null}
        {projects.map((p, i) => (
          <div key={i} className="rounded-lg border p-3">
            <p className="font-medium">{str(p.name)}</p>
            {p.description ? <p className="mt-1 text-sm">{str(p.description)}</p> : null}
            <div className="mt-2 flex flex-wrap gap-1">
              {(Array.isArray(p.technologies) ? (p.technologies as string[]) : []).map((t) => (
                <Badge key={t} variant="outline">{t}</Badge>
              ))}
            </div>
          </div>
        ))}
      </TabsContent>
      <TabsContent value="education" className="space-y-3 pt-2">
        {education.length === 0 ? <p className="text-sm text-muted-foreground">No education found.</p> : null}
        {education.map((e, i) => (
          <div key={i} className="rounded-lg border p-3 text-sm">
            <p className="font-medium">{str(e.degree) || "Education"}</p>
            <p className="text-muted-foreground">
              {[str(e.institution), str(e.end_date), str(e.grade)].filter(Boolean).join(" · ")}
            </p>
          </div>
        ))}
      </TabsContent>
      <TabsContent value="sections" className="space-y-3 pt-2">
        {version.sections.map((s) => (
          <details key={s.id} className="rounded-lg border p-3">
            <summary className="cursor-pointer text-sm font-medium">
              {s.heading_raw || humanize(s.section_type)}{" "}
              <span className="text-xs font-normal text-muted-foreground">({humanize(s.section_type)})</span>
            </summary>
            <p className="mt-2 whitespace-pre-wrap text-sm text-muted-foreground">{s.content}</p>
          </details>
        ))}
      </TabsContent>
    </Tabs>
  );
}

function VersionPanel({ resumeId, version }: { resumeId: string; version: ResumeVersionSummary }) {
  const detail = useQuery({
    queryKey: keys.resumeVersion(resumeId, version.id),
    queryFn: () => resumes.version(resumeId, version.id),
    refetchInterval: (q) =>
      isBusy(q.state.data?.processing.status ?? version.processing.status) ? 2000 : false,
  });
  if (detail.isError) return <ErrorState error={detail.error} onRetry={() => detail.refetch()} />;
  if (!detail.data) return <LoadingBlock rows={2} />;
  const p = detail.data.processing;
  if (isBusy(p.status)) {
    return (
      <div role="status" className="space-y-2 py-6 text-center text-sm text-muted-foreground">
        <Progress value={p.status === "processing" ? 60 : 20} aria-label="Processing progress" />
        Reading your resume{p.processing_stage ? ` (${humanize(p.processing_stage)})` : ""}…
      </div>
    );
  }
  if (p.status === "failed") {
    return (
      <Alert variant="destructive">
        <AlertTitle>We couldn&apos;t read this file</AlertTitle>
        <AlertDescription>{p.error_message ?? "Processing failed."}</AlertDescription>
      </Alert>
    );
  }
  return <ExtractedData version={detail.data} />;
}

export function ResumeDetailView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState("");
  const [progress, setProgress] = useState<number | null>(null);

  const resume = useQuery({
    queryKey: keys.resume(id),
    queryFn: () => resumes.get(id),
    refetchInterval: (q) =>
      q.state.data?.versions.some((v) => isBusy(v.processing.status)) ? 2000 : false,
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: keys.resume(id) });

  const rename = useMutation({
    mutationFn: (value: string) => resumes.rename(id, value),
    onSuccess: (data) => {
      queryClient.setQueryData(keys.resume(id), data);
      setEditing(false);
      toast.success("Renamed.");
    },
    onError: (err) => toast.error(errorMessage(err)),
  });

  if (resume.isError) return <ErrorState error={resume.error} onRetry={() => resume.refetch()} />;
  if (!resume.data) return <LoadingBlock rows={4} />;
  const r = resume.data;
  const versionId = selected ?? r.current_version_id ?? r.versions[0]?.id;
  const version = r.versions.find((v) => v.id === versionId);

  const uploadVersion = async (file: File) => {
    const problem = checkFile(file);
    if (problem) return toast.error(problem);
    setProgress(0);
    try {
      const result = await resumes.uploadVersion(id, file, setProgress);
      toast.success("New version uploaded.");
      setSelected(result.version.id);
      await refresh();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setProgress(null);
    }
  };

  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2">
        <Link href="/resumes"><ArrowLeft aria-hidden /> Resumes</Link>
      </Button>
      <PageHeader
        title={
          editing ? (
            <form
              className="flex gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                if (title.trim()) rename.mutate(title.trim());
              }}
            >
              <Input aria-label="Resume title" value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} autoFocus />
              <Button type="submit" disabled={rename.isPending}>Save</Button>
              <Button type="button" variant="ghost" onClick={() => setEditing(false)}>Cancel</Button>
            </form>
          ) : (
            <span className="flex items-center gap-2">
              {r.title}
              <Button variant="ghost" size="icon-sm" aria-label="Rename" onClick={() => { setTitle(r.title); setEditing(true); }}>
                <Pencil aria-hidden />
              </Button>
            </span>
          )
        }
        description={`Created ${formatDate(r.created_at)}`}
        actions={
          version?.processing.status === "completed" ? (
            <Button asChild>
              <Link href={`/analyses/new?resume_version_id=${version.id}`}>
                <BarChart3 aria-hidden /> Analyze this version
              </Link>
            </Button>
          ) : null
        }
      />

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-1">
          <CardHeader>
            <CardTitle>Versions</CardTitle>
            <CardDescription>The newest upload is the current version.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <ul className="space-y-2">
              {r.versions.map((v) => (
                <li key={v.id}>
                  <button
                    type="button"
                    onClick={() => setSelected(v.id)}
                    aria-pressed={v.id === versionId}
                    className={`w-full rounded-lg border p-3 text-left text-sm transition-colors ${v.id === versionId ? "border-primary bg-primary/5" : "hover:bg-muted"}`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium">Version {v.version_number}{v.id === r.current_version_id ? " (current)" : ""}</span>
                      <StatusBadge status={v.processing.status} />
                    </div>
                    <p className="mt-1 truncate text-xs text-muted-foreground">
                      {v.original_filename} · {formatBytes(v.file_size)}{v.page_count ? ` · ${v.page_count} pages` : ""}
                    </p>
                  </button>
                </li>
              ))}
            </ul>
            <Dropzone onFile={uploadVersion} disabled={progress !== null} label="Upload a new version, or browse" hint="PDF or DOCX, up to 10 MB." />
            {progress !== null ? <Progress value={Math.round(progress * 100)} aria-label="Upload progress" /> : null}
          </CardContent>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Extracted data{version ? ` · version ${version.version_number}` : ""}</CardTitle>
            <CardDescription>
              Everything here was read from your file; hover a skill to see where it was found.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {version ? (
              <>
                <div className="flex flex-wrap gap-2">
                  <Button variant="outline" size="sm" onClick={() => resumes.downloadFile(id, version.id, version.original_filename).catch((e) => toast.error(errorMessage(e)))}>
                    <Download aria-hidden /> Original file
                  </Button>
                  {version.processing.status === "failed" && version.processing.retryable ? (
                    <Button variant="outline" size="sm" onClick={() => resumes.retry(id, version.id).then(refresh, (e) => toast.error(errorMessage(e)))}>
                      <RotateCcw aria-hidden /> Retry processing
                    </Button>
                  ) : null}
                  {r.versions.length > 1 ? (
                    <ConfirmButton
                      title={`Delete version ${version.version_number}?`}
                      description="The file and its extracted data are deleted permanently."
                      size="sm"
                      onConfirm={async () => {
                        try {
                          await resumes.removeVersion(id, version.id);
                          setSelected(null);
                          await refresh();
                          toast.success("Version deleted.");
                        } catch (e) {
                          toast.error(errorMessage(e));
                        }
                      }}
                    >
                      <Trash2 aria-hidden /> Delete version
                    </ConfirmButton>
                  ) : null}
                </div>
                <VersionPanel key={version.id} resumeId={id} version={version} />
              </>
            ) : (
              <p className="text-sm text-muted-foreground">No versions.</p>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
