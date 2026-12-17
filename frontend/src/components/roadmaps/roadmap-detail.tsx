"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, CheckCircle2, Circle, Download, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { use, useState } from "react";
import { toast } from "sonner";

import { ConfirmButton, ErrorState, LoadingBlock, PageHeader, humanize } from "@/components/app/common";
import { ResourceLink } from "@/components/analyses/skill-gaps";
import { percent } from "@/components/roadmaps/roadmaps-view";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { roadmaps } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import type { MilestoneLevel, MilestoneResponse, RoadmapDetailResponse } from "@/lib/api/types";
import { keys } from "@/lib/query";

const LEVELS: MilestoneLevel[] = ["beginner", "intermediate", "advanced"];
const NOTES_MAX = 2000;

function Milestone({ roadmapId, m, onChanged }: { roadmapId: string; m: MilestoneResponse; onChanged: () => Promise<unknown> }) {
  const [notes, setNotes] = useState(m.notes ?? "");
  const [busy, setBusy] = useState(false);
  const done = m.status === "completed";

  const update = async (body: Parameters<typeof roadmaps.updateMilestone>[2], message: string) => {
    setBusy(true);
    try {
      await roadmaps.updateMilestone(roadmapId, m.id, body);
      await onChanged();
      toast.success(message);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="rounded-xl border bg-card p-4">
      <div className="flex flex-wrap items-start gap-3">
        <Button
          variant="ghost"
          size="icon-sm"
          disabled={busy}
          aria-pressed={done}
          aria-label={done ? `Mark "${m.title}" as not done` : `Mark "${m.title}" as done`}
          onClick={() => update({ status: done ? "open" : "completed" }, done ? "Reopened." : "Milestone completed.")}
        >
          {done ? <CheckCircle2 className="text-success" aria-hidden /> : <Circle aria-hidden />}
        </Button>
        <div className="min-w-0 flex-1">
          <p className={done ? "font-medium text-muted-foreground line-through" : "font-medium"}>{m.title}</p>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <Badge variant="outline" className="font-normal">{m.skill}</Badge>
            <span>{humanize(m.priority)} priority</span>
            {m.estimated_hours ? <span>~{m.estimated_hours} h</span> : null}
            {m.source === "user" ? <span>Added by you</span> : null}
          </div>
        </div>
        <ConfirmButton
          title="Delete this milestone?"
          description="It is removed from the roadmap."
          variant="ghost"
          size="icon-sm"
          onConfirm={async () => {
            try {
              await roadmaps.removeMilestone(roadmapId, m.id);
              await onChanged();
            } catch (err) {
              toast.error(errorMessage(err));
            }
          }}
        >
          <Trash2 aria-hidden />
          <span className="sr-only">Delete {m.title}</span>
        </ConfirmButton>
      </div>
      <details className="mt-2 pl-11 text-sm">
        <summary className="cursor-pointer text-muted-foreground">Details and notes</summary>
        <div className="mt-2 space-y-3">
          {m.reason ? <p>{m.reason}</p> : null}
          {m.objectives.length ? (
            <div>
              <h4 className="text-xs font-medium text-muted-foreground uppercase">Objectives</h4>
              <ul className="list-disc pl-5">{m.objectives.map((o) => <li key={o}>{o}</li>)}</ul>
            </div>
          ) : null}
          {m.exercises.length ? (
            <div>
              <h4 className="text-xs font-medium text-muted-foreground uppercase">Exercises</h4>
              <ul className="list-disc pl-5">{m.exercises.map((o) => <li key={o}>{o}</li>)}</ul>
            </div>
          ) : null}
          {m.project ? (
            <p><span className="font-medium">Project: </span>{m.project}</p>
          ) : null}
          {m.resources.length ? (
            <ul className="space-y-1">{m.resources.map((r) => <ResourceLink key={r.title} resource={r} />)}</ul>
          ) : null}
          <div className="space-y-1.5">
            <Label htmlFor={`notes-${m.id}`}>Your notes</Label>
            <Textarea
              id={`notes-${m.id}`}
              rows={3}
              maxLength={NOTES_MAX}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
            />
            <Button
              size="sm"
              variant="outline"
              disabled={busy || notes === (m.notes ?? "")}
              onClick={() => update({ notes }, "Notes saved.")}
            >
              Save notes
            </Button>
          </div>
        </div>
      </details>
    </li>
  );
}

function AddMilestone({ roadmap, onAdded }: { roadmap: RoadmapDetailResponse; onAdded: () => Promise<unknown> }) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ skill: "", title: "", level: "beginner" as MilestoneLevel, hours: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const hours = form.hours ? Number(form.hours) : null;
    if (!form.skill.trim() || !form.title.trim()) return setError("Skill and title are required.");
    if (hours !== null && (!Number.isInteger(hours) || hours < 1 || hours > 500)) {
      return setError("Hours must be a whole number from 1 to 500.");
    }
    setBusy(true);
    setError(null);
    try {
      await roadmaps.addMilestone(roadmap.id, {
        skill: form.skill.trim(),
        title: form.title.trim(),
        level: form.level,
        objectives: [],
        estimated_hours: hours,
      });
      await onAdded();
      setForm({ skill: "", title: "", level: "beginner", hours: "" });
      setOpen(false);
      toast.success("Milestone added.");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline"><Plus aria-hidden /> Add milestone</Button>
      </DialogTrigger>
      <DialogContent>
        <form onSubmit={submit} className="space-y-4" noValidate>
          <DialogHeader>
            <DialogTitle>Add a milestone</DialogTitle>
            <DialogDescription>Your own step, alongside the suggested ones.</DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="ms-skill">Skill</Label>
            <Input id="ms-skill" maxLength={120} value={form.skill} onChange={(e) => setForm({ ...form, skill: e.target.value })} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="ms-title">Title</Label>
            <Input id="ms-title" maxLength={200} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <Label htmlFor="ms-level">Level</Label>
              <Select value={form.level} onValueChange={(v) => setForm({ ...form, level: v as MilestoneLevel })}>
                <SelectTrigger id="ms-level" className="w-full"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {LEVELS.map((l) => <SelectItem key={l} value={l}>{humanize(l)}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="ms-hours">Hours (optional)</Label>
              <Input id="ms-hours" type="number" min={1} max={500} value={form.hours} onChange={(e) => setForm({ ...form, hours: e.target.value })} />
            </div>
          </div>
          {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
          <DialogFooter>
            <Button type="submit" disabled={busy}>Add</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function RoadmapDetailView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const router = useRouter();
  const queryClient = useQueryClient();
  const roadmap = useQuery({ queryKey: keys.roadmap(id), queryFn: () => roadmaps.get(id) });
  const refresh = async () => {
    await roadmap.refetch();
    await queryClient.invalidateQueries({ queryKey: ["roadmaps"] });
    await queryClient.invalidateQueries({ queryKey: keys.dashboard });
  };

  if (roadmap.isError) return <ErrorState error={roadmap.error} onRetry={() => roadmap.refetch()} />;
  if (!roadmap.data) return <LoadingBlock rows={4} />;
  const r = roadmap.data;

  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-3">
        <Link href="/roadmaps"><ArrowLeft aria-hidden /> Roadmaps</Link>
      </Button>
      <PageHeader
        title={r.title}
        description={[r.target_role, r.candidate_level ? `${humanize(r.candidate_level)} level` : null].filter(Boolean).join(" · ")}
        actions={
          <>
            <AddMilestone roadmap={r} onAdded={refresh} />
            <Button variant="outline" onClick={() => roadmaps.downloadReport(r.id).catch((e) => toast.error(errorMessage(e)))}>
              <Download aria-hidden /> PDF
            </Button>
            <ConfirmButton
              title="Delete this roadmap?"
              description="Its milestones and your notes are deleted permanently."
              onConfirm={async () => {
                try {
                  await roadmaps.remove(r.id);
                  await queryClient.invalidateQueries({ queryKey: ["roadmaps"] });
                  router.push("/roadmaps");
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
      <Card>
        <CardHeader>
          <CardTitle>Progress</CardTitle>
          <CardDescription>
            {r.completed} of {r.total} milestones done · about {r.estimated_hours_remaining} of {r.estimated_hours_total} hours left (an estimate)
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <Progress value={percent(r.progress)} aria-label="Overall roadmap progress" />
          <ul className="grid gap-2 text-sm sm:grid-cols-3">
            {r.levels.map((l) => (
              <li key={l.level} className="flex justify-between rounded-md border px-3 py-2">
                <span>{humanize(l.level)}</span>
                <span className="text-muted-foreground tabular-nums">{l.completed}/{l.total}</span>
              </li>
            ))}
          </ul>
          {r.analysis_id ? (
            <Link href={`/analyses/${r.analysis_id}`} className="text-sm underline">View the analysis this came from</Link>
          ) : null}
        </CardContent>
      </Card>
      {LEVELS.map((level) => {
        const items = r.milestones.filter((m) => m.level === level).sort((a, b) => a.order_index - b.order_index);
        if (!items.length) return null;
        return (
          <section key={level} aria-labelledby={`level-${level}`} className="space-y-3">
            <h2 id={`level-${level}`} className="text-lg font-semibold">{humanize(level)}</h2>
            <ul className="space-y-3">
              {items.map((m) => <Milestone key={m.id} roadmapId={r.id} m={m} onChanged={refresh} />)}
            </ul>
          </section>
        );
      })}
      {r.note ? <p className="text-xs text-muted-foreground">{r.note}</p> : null}
    </div>
  );
}
