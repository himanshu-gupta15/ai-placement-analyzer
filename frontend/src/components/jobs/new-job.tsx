"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { PageHeader } from "@/components/app/common";
import { Dropzone, checkFile } from "@/components/app/dropzone";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { jobs } from "@/lib/api/endpoints";
import { errorMessage, fieldErrors } from "@/lib/api/errors";

export const JOB_TEXT_MIN = 50;
// Mirrors the backend default DOCUMENT_MAX_TEXT_CHARS; the API is the authority.
export const JOB_TEXT_MAX = 200_000;

export const pasteSchema = z.object({
  title: z.string().trim().max(200),
  company_name: z.string().trim().max(200),
  text: z
    .string()
    .trim()
    .min(JOB_TEXT_MIN, `Paste at least ${JOB_TEXT_MIN} characters of the job description.`)
    .max(JOB_TEXT_MAX, `Keep it under ${JOB_TEXT_MAX.toLocaleString()} characters.`),
});
type PasteValues = z.infer<typeof pasteSchema>;

function PasteForm({ onCreated }: { onCreated: (id: string) => void }) {
  const [error, setError] = useState<string | null>(null);
  const form = useForm<PasteValues>({
    resolver: zodResolver(pasteSchema),
    defaultValues: { title: "", company_name: "", text: "" },
  });
  const { errors, isSubmitting } = form.formState;
  const length = useWatch({ control: form.control, name: "text" }).length;

  const submit = form.handleSubmit(async (values) => {
    setError(null);
    try {
      const job = await jobs.createFromText({
        text: values.text,
        title: values.title || undefined,
        company_name: values.company_name || undefined,
      });
      onCreated(job.id);
    } catch (err) {
      const fields = fieldErrors(err);
      for (const [name, message] of Object.entries(fields)) {
        if (name in values) form.setError(name as keyof PasteValues, { message });
      }
      setError(errorMessage(err));
    }
  });

  return (
    <form onSubmit={submit} noValidate className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-2">
          <Label htmlFor="job-title">Job title (optional)</Label>
          <Input id="job-title" placeholder="We'll detect it if you leave this blank" {...form.register("title")} />
        </div>
        <div className="space-y-2">
          <Label htmlFor="job-company">Company (optional)</Label>
          <Input id="job-company" {...form.register("company_name")} />
        </div>
      </div>
      <div className="space-y-2">
        <div className="flex items-baseline justify-between">
          <Label htmlFor="job-text">Job description</Label>
          <span className="text-xs text-muted-foreground" aria-live="polite">
            {length.toLocaleString()} / {JOB_TEXT_MAX.toLocaleString()}
          </span>
        </div>
        <Textarea
          id="job-text"
          rows={14}
          placeholder="Paste the full posting: responsibilities, requirements, nice-to-haves…"
          aria-invalid={Boolean(errors.text)}
          aria-describedby={errors.text ? "job-text-error" : undefined}
          {...form.register("text")}
        />
        {errors.text ? (
          <p id="job-text-error" className="text-sm text-destructive">
            {errors.text.message}
          </p>
        ) : null}
      </div>
      {error ? (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}
      <Button type="submit" disabled={isSubmitting}>
        {isSubmitting ? <Loader2 className="animate-spin" aria-hidden /> : null}
        Save and extract requirements
      </Button>
    </form>
  );
}

function UploadForm({ onCreated }: { onCreated: (id: string) => void }) {
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const start = async (file: File) => {
    const problem = checkFile(file);
    if (problem) return setError(problem);
    setError(null);
    setProgress(0);
    try {
      const job = await jobs.upload(file, setProgress);
      onCreated(job.id);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setProgress(null);
    }
  };
  return (
    <div className="space-y-4">
      <Dropzone onFile={start} disabled={progress !== null} />
      {progress !== null ? (
        <div role="status" aria-live="polite">
          <Progress value={Math.round(progress * 100)} aria-label="Upload progress" />
        </div>
      ) : null}
      {error ? (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}
    </div>
  );
}

export function NewJobView() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const created = async (id: string) => {
    toast.success("Saved. We're extracting the requirements now.");
    await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    await queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    router.push(`/jobs/${id}`);
  };
  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2">
        <Link href="/jobs">
          <ArrowLeft aria-hidden /> Job descriptions
        </Link>
      </Button>
      <PageHeader title="Add a job description" />
      <Card>
        <CardHeader>
          <CardTitle>Job posting</CardTitle>
          <CardDescription>
            The text is treated as data only. You can review and edit the extracted requirements next.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Tabs defaultValue="paste">
            <TabsList>
              <TabsTrigger value="paste">Paste text</TabsTrigger>
              <TabsTrigger value="upload">Upload file</TabsTrigger>
            </TabsList>
            <TabsContent value="paste" className="pt-4">
              <PasteForm onCreated={created} />
            </TabsContent>
            <TabsContent value="upload" className="pt-4">
              <UploadForm onCreated={created} />
            </TabsContent>
          </Tabs>
        </CardContent>
      </Card>
    </div>
  );
}
