import path from "node:path";

import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { linkFromEmail } from "./mail";

const RESUME = path.resolve(__dirname, "../../backend/tests/fixtures/documents/resume_standard.pdf");
const PASSWORD = "Violet-Harbor-Lantern-93";
const JOB_TEXT = `Backend Software Engineer

We are hiring a backend engineer to build and run our APIs.

Requirements:
- 2+ years of experience with Python
- Experience building REST APIs with FastAPI or Django
- Strong SQL and PostgreSQL skills
- Experience with Docker and Git

Nice to have:
- Redis, Kubernetes, AWS
- Experience with CI/CD

Responsibilities:
- Design, build and maintain backend services
- Write tests and review code`;

async function registerAndLogIn(page: Page, request: APIRequestContext, email: string) {
  await page.goto("/register");
  await page.getByLabel("Full name").fill("E2E Tester");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Confirm password").fill(PASSWORD);
  await page.getByRole("button", { name: /create account/i }).click();
  await expect(page.getByText("Check your email")).toBeVisible();

  const link = await linkFromEmail(request, email, /https?:\/\/\S+\/verify-email\?token=[\w.-]+/);
  await page.goto(new URL(link).pathname + new URL(link).search);
  await expect(page.getByText(/verified/i).first()).toBeVisible();

  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: /log in/i }).click();
  await expect(page).toHaveURL(/\/dashboard/);
}

async function deleteAccount(page: Page) {
  await page.goto("/settings");
  await page.getByRole("button", { name: "Delete my account" }).click();
  await page.getByRole("dialog").getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Delete everything" }).click();
  await expect(page.getByText(/have been deleted/)).toBeVisible();
}

async function pick(page: Page, label: string | RegExp) {
  await page.getByLabel(label).click();
  await page.getByRole("option").first().click();
}

test("the full workflow works through the UI", async ({ page, request, browser }) => {
  const email = `e2e-${Date.now()}@example.com`;

  // Register, verify, log in.
  await registerAndLogIn(page, request, email);
  await expect(page.getByText("Get started in three steps")).toBeVisible();

  // Upload a resume and wait for processing.
  await page.goto("/resumes");
  await page.getByLabel(/drop a pdf or docx/i).setInputFiles(RESUME);
  await expect(page.getByText("Ready").first()).toBeVisible({ timeout: 90_000 });
  await page.getByRole("link", { name: /resume/i }).last().click();
  await expect(page.getByRole("tab", { name: /skills/i })).toBeVisible();

  // Add a job description.
  await page.goto("/jobs/new");
  await page.getByLabel("Job title (optional)").fill("Backend Software Engineer");
  await page.getByLabel("Job description").fill(JOB_TEXT);
  await page.getByRole("button", { name: /save and extract/i }).click();
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]+$/);
  await expect(page.getByText("Requirements", { exact: true })).toBeVisible({ timeout: 90_000 });
  await expect(page.getByRole("textbox", { name: "Requirement 1", exact: true })).not.toHaveValue("");

  // Run an analysis.
  await page.goto("/analyses/new");
  await pick(page, "Resume");
  await pick(page, "Job description");
  await page.getByRole("button", { name: /start analysis/i }).click();
  await expect(page).toHaveURL(/\/analyses\/[0-9a-f-]+$/);
  await expect(page.getByText("Match score")).toBeVisible({ timeout: 180_000 });
  await expect(page.getByText("Score breakdown")).toBeVisible();
  await expect(page.getByText("Skills and evidence")).toBeVisible();
  const analysisUrl = page.url();

  // Download the PDF report.
  await page.getByRole("button", { name: /report/i }).click();
  const [pdf] = await Promise.all([page.waitForEvent("download"), page.getByRole("menuitem", { name: "PDF" }).click()]);
  expect(pdf.suggestedFilename()).toMatch(/\.pdf$/);

  // Skill gaps -> roadmap -> complete a milestone.
  await page.goto(`${analysisUrl}/skill-gaps`);
  await expect(page.getByRole("heading", { name: "Skill gaps" })).toBeVisible();
  await page.getByRole("button", { name: /create learning roadmap/i }).click();
  await expect(page).toHaveURL(/\/roadmaps\/[0-9a-f-]+$/);
  await page.getByRole("button", { name: /^Mark ".*" as done$/ }).first().click();
  await expect(page.getByText(/^1 of \d+ milestones done/)).toBeVisible();

  // Generate practice questions.
  await page.goto("/interviews/questions");
  await page.getByRole("button", { name: /generate questions/i }).click();
  await pick(page, "Analysis");
  await page.getByLabel(/how many/i).fill("3");
  await page.getByRole("dialog").getByRole("button", { name: /^generate$/i }).click();
  await expect(page.getByRole("dialog")).toBeHidden({ timeout: 180_000 });
  await expect(page.getByRole("button", { name: "Save question" }).first()).toBeVisible();

  // Mock interview: answer, get feedback, finish.
  await page.goto("/interviews/new");
  await pick(page, /based on an analysis/i);
  await page.getByRole("button", { name: /start interview/i }).click();
  await expect(page).toHaveURL(/\/interviews\/[0-9a-f-]+$/, { timeout: 180_000 });
  await page.getByLabel("Your answer").fill(
    "I would design the API with FastAPI and PostgreSQL, add indexes for the hot queries, cache reads in Redis, " +
      "and write integration tests. For example, in my last project I reduced latency by batching queries.",
  );
  await page.getByRole("button", { name: /submit answer/i }).click();
  await expect(page.getByRole("heading", { name: "Feedback" })).toBeVisible({ timeout: 180_000 });
  await page.getByRole("button", { name: "Finish" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Finish" }).click();
  await expect(page.getByText("Session summary")).toBeVisible();
  const [interviewPdf] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "PDF" }).click()]);
  expect(interviewPdf.suggestedFilename()).toMatch(/\.pdf$/);

  // History shows the session.
  await page.goto("/interviews");
  await expect(page.getByText("History")).toBeVisible();
  await expect(page.getByRole("link", { name: /engineer/i }).first()).toBeVisible();

  // Dashboard reflects real data.
  await page.goto("/dashboard");
  await expect(page.getByText("Get started in three steps")).toBeHidden();

  // Another user cannot open this user's analysis, even with its URL.
  const other = await browser.newContext();
  const otherPage = await other.newPage();
  await registerAndLogIn(otherPage, request, `e2e-other-${Date.now()}@example.com`);
  await otherPage.goto(new URL(analysisUrl).pathname);
  await expect(otherPage.getByText(/not found/i).first()).toBeVisible();
  await expect(otherPage.getByText("Match score")).toHaveCount(0);
  await deleteAccount(otherPage);
  await other.close();

  // A resume in use by an analysis can't be deleted; after deleting the analysis it can.
  await page.goto("/resumes");
  await page.getByRole("button", { name: /^Delete / }).first().click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(page.getByText(/used by analyses/i).first()).toBeVisible();
  await page.getByRole("alertdialog").getByRole("button", { name: "Cancel" }).click();

  await page.goto(analysisUrl);
  await page.getByRole("button", { name: "Delete" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(page).toHaveURL(/\/analyses$/);

  await page.goto("/resumes");
  await page.getByRole("button", { name: /^Delete / }).first().click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(page.getByText("Resume deleted.")).toBeVisible();
  await expect(page.getByRole("button", { name: /^Delete / })).toHaveCount(0);

  // Delete the account; logging in again must fail.
  await deleteAccount(page);

  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: /log in/i }).click();
  await expect(page.getByRole("alert").filter({ hasText: /don't match/ })).toBeVisible();
});

test("protected pages redirect to login", async ({ page }) => {
  await page.goto("/analyses");
  await expect(page).toHaveURL(/\/login\?next=%2Fanalyses/);
});
