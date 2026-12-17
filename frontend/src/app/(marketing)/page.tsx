import {
  ArrowRight,
  BarChart3,
  CheckCircle2,
  CircleMinus,
  FileText,
  Lock,
  Map as MapIcon,
  MessageSquare,
  Quote,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { Logo } from "@/components/app/logo";
import { ThemeToggle } from "@/components/app/theme-toggle";
import { DeletedNotice } from "@/components/marketing/deleted-notice";
import { ScoreRing } from "@/components/charts/score-ring";
import { Reveal } from "@/components/marketing/reveal";
import { Button } from "@/components/ui/button";

export const metadata: Metadata = {
  title: "Placement Analyzer: see how your resume matches a job, with evidence",
  description:
    "Upload a resume and a job description. Get an evidence-backed match score, skill gaps, a learning roadmap and mock interview practice.",
};

const STEPS = [
  { title: "Upload your resume", text: "PDF or DOCX. We extract sections, skills, experience and projects." },
  { title: "Add a job description", text: "Paste it or upload it. Requirements are extracted and stay editable." },
  { title: "Get your analysis", text: "A score from fixed rules, with quotes from your resume as evidence." },
  { title: "Close the gaps", text: "A roadmap for missing skills and interview practice for the role." },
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

const H2 = "text-3xl leading-[1.15] font-semibold tracking-[-0.03em] text-balance md:text-4xl";
const WRAP = "mx-auto w-full max-w-[1160px] px-4 sm:px-8";

function ExampleCard() {
  const rows = [
    { skill: "Python", status: "Matched", icon: CheckCircle2, tone: "text-success", quote: "Built a FastAPI service handling 2k requests/min" },
    { skill: "PostgreSQL", status: "Partial · listed only", icon: CircleMinus, tone: "text-warning", quote: null },
    { skill: "Kubernetes", status: "Missing", icon: XCircle, tone: "text-destructive", quote: null },
  ];
  return (
    <figure className="rounded-2xl border bg-card p-6 shadow-[0_1px_2px_rgb(9_9_11/0.04),0_24px_48px_-16px_rgb(9_9_11/0.12)]">
      <figcaption className="mb-4.5 flex items-center justify-between gap-3">
        <span className="label-caps">Illustrative example</span>
        <span className="text-xs text-muted-foreground">Not real user data</span>
      </figcaption>
      <div className="flex items-center gap-4.5 border-b pb-5">
        <ScoreRing score={72} color="var(--viz-warning)" size={84} />
        <div>
          <p className="font-semibold">Partial match</p>
          <p className="mt-1 text-[13.5px] text-muted-foreground">Backend Engineer · 8 required skills checked</p>
        </div>
      </div>
      <ul className="divide-y">
        {rows.map((r) => (
          <li key={r.skill} className="py-3.5 text-sm last:pb-0">
            <div className="flex items-center gap-2">
              <r.icon className={`size-4 ${r.tone}`} aria-hidden />
              <span className="font-medium">{r.skill}</span>
              <span className={`ml-auto text-xs ${r.tone}`}>{r.status}</span>
            </div>
            {r.quote ? <q className="mt-2 block pl-6 text-[13px] text-muted-foreground">{r.quote}</q> : null}
          </li>
        ))}
      </ul>
    </figure>
  );
}

export default function LandingPage() {
  return (
    <div className="flex min-h-dvh flex-col bg-card">
      <Suspense fallback={null}>
        <DeletedNotice />
      </Suspense>
      {/* 1. Navigation */}
      <header className="sticky top-0 z-40 border-b bg-card/85 backdrop-blur">
        <div className={`${WRAP} flex h-16 items-center gap-7`}>
          <Logo />
          <nav aria-label="Main" className="hidden gap-6 text-sm text-muted-foreground lg:flex">
            <a href="#how" className="hover:text-foreground">How it works</a>
            <a href="#scoring" className="hover:text-foreground">Scoring</a>
            <a href="#pricing" className="hover:text-foreground">Pricing</a>
            <a href="#faq" className="hover:text-foreground">FAQ</a>
          </nav>
          <div className="ml-auto flex items-center gap-1 sm:gap-2">
            <span className="hidden sm:block"><ThemeToggle /></span>
            <Button asChild variant="ghost" size="sm"><Link href="/login">Log in</Link></Button>
            <Button asChild size="sm"><Link href="/register">Get started</Link></Button>
          </div>
        </div>
      </header>

      <main id="main" className="flex-1">
        {/* 2. Hero */}
        <section className="bg-[radial-gradient(1000px_420px_at_70%_0%,color-mix(in_srgb,var(--brand)_10%,transparent),transparent_70%)]">
          <div className={`${WRAP} grid gap-12 py-16 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)] lg:items-center lg:gap-16 lg:py-24`}>
            <Reveal>
              <p className="inline-flex h-7 items-center gap-2 rounded-full border bg-card pr-3 pl-1.5 text-[12.5px]">
                <span className="rounded-full bg-primary px-2 py-0.5 text-[11px] font-medium text-primary-foreground">Beta</span>
                Free while in beta
              </p>
              <h1 className="mt-5.5 text-[40px] leading-[1.06] font-semibold tracking-[-0.045em] text-balance md:text-[58px] md:leading-[1.04]">
                Know how your resume matches the job, and prove it.
              </h1>
              <p className="mt-5.5 max-w-[520px] text-lg leading-relaxed text-muted-foreground text-pretty">
                Upload a resume and a job description. Get a match score backed by quotes from your own resume, a plan
                for the skills you&apos;re missing, and interview practice for the role.
              </p>
              <div className="mt-8 flex flex-wrap gap-2.5">
                <Button asChild size="lg"><Link href="/register">Analyse my resume <ArrowRight aria-hidden /></Link></Button>
                <Button asChild size="lg" variant="outline"><a href="#how">See how it works</a></Button>
              </div>
              <p className="mt-5.5 text-[13px] text-muted-foreground">
                PDF or DOCX · Score from fixed rules · Delete your data any time
              </p>
            </Reveal>
            <Reveal delay={0.1}>
              <ExampleCard />
            </Reveal>
          </div>
        </section>

        {/* 3. How it works */}
        <section id="how" className="scroll-mt-16 border-t">
          <div className={`${WRAP} py-16 md:py-22`}>
            <p className="label-caps">How it works</p>
            <h2 className={`${H2} mt-3 max-w-2xl`}>A number alone doesn&apos;t help you improve. Evidence does.</h2>
            <p className="mt-4 max-w-2xl text-muted-foreground text-pretty">
              Most resume checkers give you a score and a list of keywords. We show the evidence behind every point, so
              you know exactly what to fix.
            </p>
            <ol className="mt-12 grid gap-x-6 border-t border-foreground sm:grid-cols-2 lg:grid-cols-4">
              {STEPS.map((s, i) => (
                <li key={s.title} className="pt-5 pb-4">
                  <span className="font-mono text-xs text-muted-foreground" aria-hidden>0{i + 1}</span>
                  <h3 className="mt-2.5 font-semibold">{s.title}</h3>
                  <p className="mt-1.5 text-sm leading-normal text-muted-foreground">{s.text}</p>
                </li>
              ))}
            </ol>
          </div>
        </section>

        {/* 4. Features */}
        <section className="border-y bg-background">
          <div className={`${WRAP} py-16 md:py-22`}>
            <h2 className={H2}>Everything for one application</h2>
            <ul className="mt-10 grid gap-px overflow-hidden rounded-xl border bg-border sm:grid-cols-2 lg:grid-cols-3">
              {FEATURES.map((f) => (
                <li key={f.title} className="bg-card p-6.5">
                  <span className="grid size-8.5 place-items-center rounded-[9px] border">
                    <f.icon className="size-4" aria-hidden />
                  </span>
                  <h3 className="mt-4 text-[15px] font-semibold">{f.title}</h3>
                  <p className="mt-1.5 text-sm leading-normal text-muted-foreground">{f.text}</p>
                </li>
              ))}
            </ul>
          </div>
        </section>

        {/* 5. Scoring transparency */}
        <section id="scoring" className={`${WRAP} grid scroll-mt-16 gap-10 py-16 md:grid-cols-2 md:items-center md:gap-16 md:py-22`}>
          <Reveal>
            <p className="label-caps mb-3">Scoring</p>
            <h2 className={H2}>A score that is calculated, not invented</h2>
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
              <caption className="label-caps mb-2 text-left">Default weights (out of 100)</caption>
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
                    <th scope="row" className="py-2.5 text-left font-normal">{label}</th>
                    <td className="py-2.5 text-right font-mono text-[13px]">{weight}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-muted-foreground">Parts a job description doesn&apos;t ask for are left out and the rest re-weighted.</p>
          </Reveal>
        </section>

        {/* 6. Privacy and security */}
        <section className="border-y bg-background">
          <div className={`${WRAP} py-16`}>
            <Reveal className="grid gap-8 md:grid-cols-[auto_1fr] md:items-start">
              <span className="grid size-11 place-items-center rounded-[10px] border bg-card"><Lock className="size-5" aria-hidden /></span>
              <div>
                <h2 className="text-2xl font-semibold tracking-[-0.025em]">Your documents stay yours</h2>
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

        {/* 7. Pricing */}
        <section id="pricing" className={`${WRAP} scroll-mt-16 py-16 md:py-22`}>
          <h2 className={`${H2} text-center`}>Pricing</h2>
          <Reveal className="mx-auto mt-10 max-w-md rounded-2xl border p-6 text-center">
            <p className="label-caps">Beta</p>
            <p className="mt-2 text-5xl font-semibold tracking-[-0.04em]">Free</p>
            <p className="mt-2 text-sm text-muted-foreground">
              Every feature, while we&apos;re in beta. Some actions have hourly limits. There are no paid plans yet; if that
              changes, we&apos;ll tell you before anything is charged.
            </p>
            <Button asChild className="mt-6 w-full"><Link href="/register">Create a free account</Link></Button>
          </Reveal>
        </section>

        {/* 8. FAQ */}
        <section id="faq" className="scroll-mt-16 border-t bg-background">
          <div className="mx-auto max-w-3xl px-4 py-16">
            <h2 className={`${H2} text-center`}>Questions</h2>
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

        {/* 9. Call to action: always dark, in both themes */}
        <section className="border-t">
          <Reveal className={`${WRAP} py-16 md:py-22`}>
            <div className="flex flex-wrap items-center justify-between gap-6 rounded-[20px] border border-white/10 bg-[#09090b] p-8 text-white md:p-14">
              <div>
                <h2 className="text-2xl font-semibold tracking-[-0.03em] text-balance md:text-[32px] md:leading-tight">
                  See where you stand for your next application
                </h2>
                <p className="mt-2.5 text-zinc-400">It takes a resume, a job description and about a minute.</p>
              </div>
              <Button asChild size="lg" className="bg-white text-[#09090b] hover:bg-white/90">
                <Link href="/register">Get started free</Link>
              </Button>
            </div>
          </Reveal>
        </section>
      </main>

      <footer className="border-t">
        <div className="mx-auto flex max-w-[1160px] flex-col gap-2 px-4 py-6 sm:px-8 text-xs text-muted-foreground sm:flex-row sm:justify-between">
          <span>Placement Analyzer · beta</span>
          <span>Scores are estimates of resume-to-job alignment, not hiring decisions.</span>
        </div>
      </footer>
    </div>
  );
}
