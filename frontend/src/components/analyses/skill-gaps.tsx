"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowLeft, Download, ExternalLink, Loader2, Map as MapIcon } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { use } from "react";
import { toast } from "sonner";

import { ErrorState, LoadingBlock, PageHeader, humanize } from "@/components/app/common";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { analyses, roadmaps } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import type { GapDetail, Resource } from "@/lib/api/types";
import { keys } from "@/lib/query";

/** Only http(s) links are rendered as links; anything else is shown as text. */
export function safeHref(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : null;
  } catch {
    return null;
  }
}

export function ResourceLink({ resource }: { resource: Resource }) {
  const href = safeHref(resource.url);
  return (
    <li className="text-sm">
      {href ? (
        <a href={href} target="_blank" rel="noopener noreferrer nofollow" className="inline-flex items-center gap-1 underline">
          {resource.title} <ExternalLink className="size-3" aria-hidden />
          <span className="sr-only">(opens in a new tab)</span>
        </a>
      ) : (
        resource.title
      )}
      <span className="ml-1 text-xs text-muted-foreground">{humanize(resource.kind)}</span>
    </li>
  );
}

function GapItem({ gap }: { gap: GapDetail }) {
  return (
    <AccordionItem value={`${gap.skill}-${gap.gap_type}`}>
      <AccordionTrigger>
        <span className="flex flex-wrap items-center gap-2 text-left">
          <span className="font-medium">{gap.skill}</span>
          <Badge variant="outline" className="font-normal">{humanize(gap.priority)} priority</Badge>
          <span className="text-xs font-normal text-muted-foreground">about {gap.estimated_hours} h</span>
        </span>
      </AccordionTrigger>
      <AccordionContent className="space-y-4">
        <p>{gap.why_it_matters}</p>
        <div className="grid gap-4 md:grid-cols-2">
          <div>
            <h4 className="mb-1 text-xs font-medium text-muted-foreground uppercase">The job asks for</h4>
            <ul className="space-y-1">
              {gap.job_evidence.map((q, i) => <li key={i}><q className="italic">{q}</q></li>)}
            </ul>
          </div>
          <div>
            <h4 className="mb-1 text-xs font-medium text-muted-foreground uppercase">Your resume today</h4>
            <p>{gap.current_status}</p>
            {gap.current_evidence ? <q className="mt-1 block text-muted-foreground italic">{gap.current_evidence}</q> : null}
          </div>
        </div>
        {gap.milestones.length ? (
          <div>
            <h4 className="mb-1 text-xs font-medium text-muted-foreground uppercase">Suggested steps</h4>
            <ol className="space-y-2">
              {gap.milestones.map((m) => (
                <li key={m.level} className="rounded-md border p-2">
                  <span className="font-medium">{humanize(m.level)}: {m.title}</span>
                  <span className="ml-1 text-xs text-muted-foreground">~{m.estimated_hours} h</span>
                  <ul className="mt-1 list-disc pl-5 text-muted-foreground">
                    {m.objectives.map((o) => <li key={o}>{o}</li>)}
                  </ul>
                </li>
              ))}
            </ol>
          </div>
        ) : null}
        {gap.project_ideas.length ? (
          <div>
            <h4 className="mb-1 text-xs font-medium text-muted-foreground uppercase">Project ideas</h4>
            <ul className="list-disc pl-5">{gap.project_ideas.map((p) => <li key={p}>{p}</li>)}</ul>
          </div>
        ) : null}
        {gap.resources.length ? (
          <div>
            <h4 className="mb-1 text-xs font-medium text-muted-foreground uppercase">Resources</h4>
            <ul className="space-y-1">{gap.resources.map((r) => <ResourceLink key={r.title} resource={r} />)}</ul>
          </div>
        ) : null}
      </AccordionContent>
    </AccordionItem>
  );
}

const SECTIONS = [
  ["missing_required", "Missing required skills", "These count most towards the score."],
  ["missing_preferred", "Missing preferred skills", "Nice to have; they lift the score less."],
  ["needs_evidence", "Listed but not shown", "You list these; show them in experience or a project."],
  ["partial", "Partly covered", "You have related skills; close the difference."],
] as const;

export function SkillGapsView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const router = useRouter();
  const report = useQuery({ queryKey: keys.skillGaps(id), queryFn: () => analyses.skillGaps(id) });
  const create = useMutation({
    mutationFn: () => roadmaps.create(id),
    onSuccess: (roadmap) => {
      toast.success(roadmap.reused ? "You already have a roadmap for this analysis." : "Roadmap created.");
      router.push(`/roadmaps/${roadmap.id}`);
    },
    onError: (err) => toast.error(errorMessage(err)),
  });

  if (report.isError) return <ErrorState error={report.error} onRetry={() => report.refetch()} />;
  if (!report.data) return <LoadingBlock rows={4} />;
  const r = report.data;
  const total = SECTIONS.reduce((n, [key]) => n + r[key].length, 0);

  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2">
        <Link href={`/analyses/${id}`}><ArrowLeft aria-hidden /> Analysis</Link>
      </Button>
      <PageHeader
        title="Skill gaps"
        description={[r.target_role, r.candidate_level ? `${humanize(r.candidate_level)} level` : null].filter(Boolean).join(" · ")}
        actions={
          <>
            <Button variant="outline" onClick={() => analyses.downloadSkillGaps(id).catch((e) => toast.error(errorMessage(e)))}>
              <Download aria-hidden /> PDF
            </Button>
            <Button disabled={create.isPending || total === 0} onClick={() => create.mutate()}>
              {create.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <MapIcon aria-hidden />}
              Create learning roadmap
            </Button>
          </>
        }
      />
      {r.suggested_to_learn.length ? (
        <Card>
          <CardHeader>
            <CardTitle>Start here</CardTitle>
            <CardDescription>Your top gaps, in priority order.</CardDescription>
          </CardHeader>
          <CardContent>
            <ol className="flex flex-wrap gap-2">
              {r.suggested_to_learn.map((s, i) => (
                <li key={s}><Badge variant="secondary">{i + 1}. {s}</Badge></li>
              ))}
            </ol>
          </CardContent>
        </Card>
      ) : null}
      {SECTIONS.map(([key, title, description]) =>
        r[key].length ? (
          <Card key={key}>
            <CardHeader>
              <CardTitle>{title} ({r[key].length})</CardTitle>
              <CardDescription>{description}</CardDescription>
            </CardHeader>
            <CardContent>
              <Accordion type="multiple">
                {r[key].map((g) => <GapItem key={g.skill} gap={g} />)}
              </Accordion>
            </CardContent>
          </Card>
        ) : null,
      )}
      {total === 0 ? (
        <Card><CardContent className="py-8 text-center text-sm text-muted-foreground">No gaps found for this analysis.</CardContent></Card>
      ) : null}
      {r.existing_skills.length ? (
        <Card>
          <CardHeader><CardTitle>Already covered ({r.existing_skills.length})</CardTitle></CardHeader>
          <CardContent>
            <ul className="flex flex-wrap gap-2">
              {r.existing_skills.map((s) => <li key={s.skill}><Badge variant="outline">{s.skill}</Badge></li>)}
            </ul>
          </CardContent>
        </Card>
      ) : null}
      <p className="text-xs text-muted-foreground">{r.disclaimer}</p>
    </div>
  );
}
