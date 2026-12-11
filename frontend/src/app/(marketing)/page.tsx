import {
  ArrowRight,
  BarChart3,
  CheckCircle2,
  CircleMinus,
  FileSearch,
  FileText,
  Lock,
  Map as MapIcon,
  MessageSquare,
  Quote,
  ShieldCheck,
  Target,
  XCircle,
} from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { Logo } from "@/components/app/logo";
import { ThemeToggle } from "@/components/app/theme-toggle";
import { DeletedNotice } from "@/components/marketing/deleted-notice";
import { Reveal } from "@/components/marketing/reveal";
import { Button } from "@/components/ui/button";

export const metadata: Metadata = {
  title: "Placement Analyzer: see how your resume matches a job, with evidence",
  description:
    "Upload a resume and a job description. Get an evidence-backed match score, skill gaps, a learning roadmap and mock interview practice.",
};

const STEPS = [
  { icon: FileText, title: "Upload your resume", text: "PDF or DOCX. We extract sections, skills, experience and projects." },
  { icon: FileSearch, title: "Add a job description", text: "Paste it or upload it. Requirements are extracted and stay editable." },
  { icon: BarChart3, title: "Get your analysis", text: "A score from fixed rules, with quotes from your resume as evidence." },
  { icon: Target, title: "Close the gaps", text: "A roadmap for missing skills and interview practice for the role." },
];

const FEATURES = [
  { icon: Quote, title: "Evidence, not guesses", text: "Every matched skill links to the exact line in your resume that shows it. No quote, no credit." },
  { icon: BarChart3, title: "A score you can audit", text: "Required skills, experience, projects, education and ATS readability, each weighted and explained." },
  { icon: MapIcon, title: "Learning roadmaps", text: "Beginner to advanced milestones for each gap, with project ideas and progress tracking." },
  { icon: MessageSquare, title: "Mock interviews", text: "Questions tailored to the job, rubric-based feedback on six criteria and follow-up questions." },
  { icon: FileText, title: "Reports to keep", text: "Download analyses, skill-gap reports, roadmaps and interview feedback as PDF." },
  { icon: ShieldCheck, title: "Private by default", text: "Only you can see your documents. Delete any of them, or your whole account, at any time." },
];

const FAQ = [
  {
    q: "Does AI decide my score?",
    a: "No. The score is calculated by fixed, documented rules from the evidence found in your resume, so the same documents always get the same score. AI only writes the plain-language explanation, questions and interview feedback, and its output is validated before it's shown.",
  },
  {
    q: "Is this what recruiters or ATS software will see?",
    a: "No tool can promise that. The score is an estimate of keyword and evidence alignment between your resume and one job description. It is not a hiring decision or a prediction of one.",
  },
  {
    q: "Which files work?",
    a: "Text-based PDF and DOCX files up to 10 MB. Scanned images can't be read yet.",
  },
  {
    q: "What happens to my data?",
    a: "Your files are stored privately and only used for your account. When AI features are on, relevant excerpts are sent to the configured AI provider. You can delete any document, or your whole account, from the app.",
  },
  {
    q: "What does it cost?",
    a: "Nothing while it's in beta. Some actions have hourly limits to keep the service fair and running.",
  },
];

function ExampleCard() {
  const rows = [
    { skill: "Python", status: "Matched", icon: CheckCircle2, tone: "text-success", quote: "Built a FastAPI service handling 2k requests/min" },
    { skill: "PostgreSQL", status: "Partial", icon: CircleMinus, tone: "text-warning", quote: "Listed under Skills only" },
    { skill: "Kubernetes", status: "Missing", icon: XCircle, tone: "text-destructive", quote: null },
  ];
  return (
    <figure className="rounded-2xl border bg-card p-5 shadow-sm">
      <figcaption className="mb-4 flex items-center justify-between text-xs text-muted-foreground">
        <span className="font-medium tracking-wide uppercase">Illustrative example</span>
        <span>Not real user data</span>
      </figcaption>
      <div className="flex items-end gap-3">
        <span className="text-5xl font-semibold tabular-nums">72</span>
        <span className="pb-1.5 text-muted-foreground">/100 · partial match</span>
      </div>
      <ul className="mt-5 space-y-3">
        {rows.map((r) => (
          <li key={r.skill} className="text-sm">
            <div className="flex items-center gap-2">
              <r.icon className={`size-4 ${r.tone}`} aria-hidden />
              <span className="font-medium">{r.skill}</span>
              <span className="text-xs text-muted-foreground">{r.status}</span>
            </div>
            {r.quote ? <q className="mt-0.5 block border-l-2 pl-3 text-xs text-muted-foreground italic">{r.quote}</q> : null}
          </li>
        ))}
      </ul>
    </figure>
  );
}

export default function LandingPage() {
  return (
    <div className="flex min-h-dvh flex-col">
      <Suspense fallback={null}>
        <DeletedNotice />
      </Suspense>
      {/* 1. Navigation */}
      <header className="sticky top-0 z-40 border-b bg-background/80 backdrop-blur">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between px-4">
          <Logo />
          <nav aria-label="Main" className="flex items-center gap-1 sm:gap-2">
            <a href="#how" className="hidden px-2 text-sm text-muted-foreground hover:text-foreground sm:inline">How it works</a>
            <a href="#pricing" className="hidden px-2 text-sm text-muted-foreground hover:text-foreground sm:inline">Pricing</a>
            <ThemeToggle />
            <Button asChild variant="ghost" size="sm"><Link href="/login">Log in</Link></Button>
            <Button asChild size="sm"><Link href="/register">Get started</Link></Button>
          </nav>
        </div>
      </header>

      <main id="main" className="flex-1">
        {/* 2. Hero */}
        <section className="mx-auto grid max-w-6xl gap-12 px-4 py-16 md:grid-cols-2 md:items-center md:py-24">
          <Reveal>
            <p className="mb-3 inline-flex rounded-full border px-3 py-1 text-xs text-muted-foreground">Free during beta</p>
            <h1 className="text-4xl font-semibold tracking-tight text-balance md:text-5xl">
              Know how your resume matches the job, and prove it.
            </h1>
            <p className="mt-4 max-w-xl text-lg text-muted-foreground text-pretty">
              Upload a resume and a job description. Get a match score backed by quotes from your own resume, a plan
              for the skills you&apos;re missing, and interview practice for the role.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Button asChild size="lg"><Link href="/register">Analyse my resume <ArrowRight aria-hidden /></Link></Button>
              <Button asChild size="lg" variant="outline"><a href="#how">See how it works</a></Button>
            </div>
          </Reveal>
          <Reveal delay={0.1}>
            <ExampleCard />
          </Reveal>
        </section>

        {/* 3. Problem */}
        <section className="border-y bg-muted/40">
          <div className="mx-auto max-w-3xl px-4 py-16 text-center">
            <Reveal>
              <h2 className="text-2xl font-semibold tracking-tight md:text-3xl">A number alone doesn&apos;t help you improve</h2>
              <p className="mt-4 text-muted-foreground text-pretty">
                Most resume checkers give you a score and a list of keywords. You can&apos;t see why, and you can&apos;t
                tell whether the skill you listed actually counts. We show the evidence behind every point, so you know
                exactly what to fix.
              </p>
            </Reveal>
          </div>
        </section>

        {/* 4. How it works */}
        <section id="how" className="mx-auto max-w-6xl scroll-mt-20 px-4 py-16 md:py-24">
          <h2 className="text-center text-2xl font-semibold tracking-tight md:text-3xl">How it works</h2>
          <ol className="mt-10 grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
            {STEPS.map((s, i) => (
              <li key={s.title}>
                <Reveal delay={i * 0.05} className="h-full rounded-xl border p-5">
                  <span className="text-xs text-muted-foreground">Step {i + 1}</span>
                  <s.icon className="mt-2 size-6 text-primary" aria-hidden />
                  <h3 className="mt-3 font-medium">{s.title}</h3>
                  <p className="mt-1 text-sm text-muted-foreground">{s.text}</p>
                </Reveal>
              </li>
            ))}
          </ol>
        </section>

        {/* 5. Features */}
        <section className="border-t bg-muted/40">
          <div className="mx-auto max-w-6xl px-4 py-16 md:py-24">
            <h2 className="text-center text-2xl font-semibold tracking-tight md:text-3xl">Everything you need for one application</h2>
            <ul className="mt-10 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
              {FEATURES.map((f, i) => (
                <li key={f.title}>
                  <Reveal delay={i * 0.04} className="h-full rounded-xl border bg-card p-5">
                    <f.icon className="size-6 text-primary" aria-hidden />
                    <h3 className="mt-3 font-medium">{f.title}</h3>
                    <p className="mt-1 text-sm text-muted-foreground">{f.text}</p>
                  </Reveal>
                </li>
              ))}
            </ul>
          </div>
        </section>

        {/* 6. Scoring transparency */}
        <section className="mx-auto grid max-w-6xl gap-10 px-4 py-16 md:grid-cols-2 md:items-center md:py-24">
          <Reveal>
            <h2 className="text-2xl font-semibold tracking-tight md:text-3xl">A score that is calculated, not invented</h2>
            <p className="mt-4 text-muted-foreground">
              The score comes from fixed rules: a skill counts fully only when your experience or projects show it, and
              half when it is only listed. The same resume and job always get the same score, and every analysis records
              the rules version it used.
            </p>
            <p className="mt-3 text-muted-foreground">
              AI writes the explanation and the coaching, and its output is checked against your resume before you see it.
            </p>
          </Reveal>
          <Reveal delay={0.1}>
            <table className="w-full text-sm">
              <caption className="mb-2 text-left text-xs text-muted-foreground">Default weights (out of 100)</caption>
              <tbody className="tabular-nums">
                {[
                  ["Required skills", 40],
                  ["Experience", 20],
                  ["Projects", 15],
                  ["Preferred skills", 10],
                  ["Education", 10],
                  ["ATS readability", 5],
                ].map(([label, weight]) => (
                  <tr key={label} className="border-b">
                    <th scope="row" className="py-2 text-left font-normal">{label}</th>
                    <td className="py-2 text-right">{weight}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-muted-foreground">Parts a job description doesn&apos;t ask for are left out and the rest re-weighted.</p>
          </Reveal>
        </section>

        {/* 7. Privacy and security */}
        <section className="border-y bg-muted/40">
          <div className="mx-auto max-w-6xl px-4 py-16">
            <Reveal className="grid gap-8 md:grid-cols-[auto_1fr] md:items-start">
              <Lock className="size-10 text-primary" aria-hidden />
              <div>
                <h2 className="text-2xl font-semibold tracking-tight">Your documents stay yours</h2>
                <ul className="mt-4 grid gap-2 text-sm text-muted-foreground sm:grid-cols-2">
                  <li>Only your account can see your files and results.</li>
                  <li>Uploaded files are checked and treated as data, never as instructions.</li>
                  <li>Delete a document and its text, file and search index go with it.</li>
                  <li>Delete your account and everything is removed.</li>
                </ul>
              </div>
            </Reveal>
          </div>
        </section>

        {/* 8. Pricing */}
        <section id="pricing" className="mx-auto max-w-6xl scroll-mt-20 px-4 py-16 md:py-24">
          <h2 className="text-center text-2xl font-semibold tracking-tight md:text-3xl">Pricing</h2>
          <Reveal className="mx-auto mt-10 max-w-md rounded-2xl border p-6 text-center">
            <p className="text-sm font-medium text-muted-foreground">Beta</p>
            <p className="mt-2 text-5xl font-semibold">Free</p>
            <p className="mt-2 text-sm text-muted-foreground">
              Every feature, while we&apos;re in beta. Some actions have hourly limits. There are no paid plans yet; if that
              changes, we&apos;ll tell you before anything is charged.
            </p>
            <Button asChild className="mt-6 w-full"><Link href="/register">Create a free account</Link></Button>
          </Reveal>
        </section>

        {/* 9. FAQ */}
        <section className="border-t bg-muted/40">
          <div className="mx-auto max-w-3xl px-4 py-16">
            <h2 className="text-center text-2xl font-semibold tracking-tight md:text-3xl">Questions</h2>
            <div className="mt-8 divide-y rounded-xl border bg-card">
              {FAQ.map((f) => (
                <details key={f.q} className="group p-4">
                  <summary className="cursor-pointer font-medium">{f.q}</summary>
                  <p className="mt-2 text-sm text-muted-foreground">{f.a}</p>
                </details>
              ))}
            </div>
          </div>
        </section>

        {/* 10. Call to action */}
        <section className="mx-auto max-w-6xl px-4 py-16 text-center md:py-24">
          <Reveal>
            <h2 className="text-2xl font-semibold tracking-tight md:text-3xl">See where you stand for your next application</h2>
            <p className="mt-3 text-muted-foreground">It takes a resume, a job description and about a minute.</p>
            <Button asChild size="lg" className="mt-6"><Link href="/register">Get started free <ArrowRight aria-hidden /></Link></Button>
          </Reveal>
        </section>
      </main>

      <footer className="border-t">
        <div className="mx-auto flex max-w-6xl flex-col gap-2 px-4 py-6 text-xs text-muted-foreground sm:flex-row sm:justify-between">
          <span>Placement Analyzer · beta</span>
          <span>Scores are estimates of resume-to-job alignment, not hiring decisions.</span>
        </div>
      </footer>
    </div>
  );
}
