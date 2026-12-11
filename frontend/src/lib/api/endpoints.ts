/** Typed wrappers for every backend endpoint the UI uses. */

import { api, download, upload } from "./client";
import type {
  ActiveSessionResponse,
  AnalysisDetailResponse,
  AnalysisListItem,
  AnalysisStatus,
  AnalysisSummary,
  AnalyticsResponse,
  CategoryResponse,
  CompareResponse,
  CompareSessionsResponse,
  CreateMilestoneRequest,
  CreateSessionRequest,
  DashboardSummary,
  Difficulty,
  GenerateQuestionsRequest,
  GenerateQuestionsResponse,
  JobDetail,
  JobSummary,
  MessageResponse,
  MilestoneResponse,
  Page,
  QuestionCategory,
  QuestionPage,
  QuestionResponse,
  RequirementInput,
  ResumeDetail,
  ResumeSummary,
  ResumeVersionDetail,
  ResumeVersionSummary,
  RoadmapDetailResponse,
  RoadmapSummary,
  SessionDetailResponse,
  SessionResponse,
  SessionStatus,
  SessionSummaryResponse,
  SkillGapReportResponse,
  ThemePreference,
  UpdateJobRequest,
  UpdateMilestoneRequest,
  UploadAccepted,
  UserResponse,
} from "./types";

/** LLM-backed calls (generation, evaluation) can take a while. */
const AI_TIMEOUT_MS = 180_000;

export const auth = {
  register: (body: { email: string; password: string; full_name: string }) =>
    api<MessageResponse>("/auth/register", { method: "POST", json: body }),
  login: (body: { email: string; password: string }) =>
    api<SessionResponse>("/auth/login", { method: "POST", json: body }),
  logout: () => api<void>("/auth/logout", { method: "POST" }),
  logoutAll: () => api<void>("/auth/logout-all", { method: "POST" }),
  verifyEmail: (token: string) =>
    api<MessageResponse>("/auth/verify-email", { method: "POST", json: { token } }),
  resendVerification: () => api<MessageResponse>("/auth/resend-verification", { method: "POST" }),
  forgotPassword: (email: string) =>
    api<MessageResponse>("/auth/forgot-password", { method: "POST", json: { email } }),
  resetPassword: (token: string, new_password: string) =>
    api<MessageResponse>("/auth/reset-password", {
      method: "POST",
      json: { token, new_password },
    }),
};

export const users = {
  me: (signal?: AbortSignal) => api<UserResponse>("/users/me", { signal }),
  update: (body: { full_name?: string; theme_preference?: ThemePreference }) =>
    api<UserResponse>("/users/me", { method: "PATCH", json: body }),
  changePassword: (current_password: string, new_password: string) =>
    api<SessionResponse>("/users/me/change-password", {
      method: "POST",
      json: { current_password, new_password },
    }),
  deleteAccount: (password: string) =>
    api<void>("/users/me", { method: "DELETE", json: { password } }),
  sessions: () => api<ActiveSessionResponse[]>("/users/me/sessions"),
  revokeSession: (id: string) => api<void>(`/users/me/sessions/${id}`, { method: "DELETE" }),
};

export const dashboard = {
  summary: () => api<DashboardSummary>("/dashboard/summary"),
};

export const resumes = {
  list: (page = 1, page_size = 20) =>
    api<Page<ResumeSummary>>("/resumes", { query: { page, page_size } }),
  get: (id: string) => api<ResumeDetail>(`/resumes/${id}`),
  version: (id: string, versionId: string) =>
    api<ResumeVersionDetail>(`/resumes/${id}/versions/${versionId}`),
  upload: (file: File, title: string | undefined, onProgress?: (f: number) => void) => {
    const form = new FormData();
    form.append("file", file);
    if (title) form.append("title", title);
    return upload<UploadAccepted>("/resumes", form, onProgress);
  },
  uploadVersion: (id: string, file: File, onProgress?: (f: number) => void) => {
    const form = new FormData();
    form.append("file", file);
    return upload<UploadAccepted>(`/resumes/${id}/versions`, form, onProgress);
  },
  rename: (id: string, title: string) =>
    api<ResumeDetail>(`/resumes/${id}`, { method: "PATCH", json: { title } }),
  remove: (id: string) => api<void>(`/resumes/${id}`, { method: "DELETE" }),
  removeVersion: (id: string, versionId: string) =>
    api<void>(`/resumes/${id}/versions/${versionId}`, { method: "DELETE" }),
  retry: (id: string, versionId: string) =>
    api<ResumeVersionSummary>(`/resumes/${id}/versions/${versionId}/retry`, { method: "POST" }),
  downloadFile: (id: string, versionId: string, name: string) =>
    download(`/resumes/${id}/versions/${versionId}/file`, name),
};

export const jobs = {
  list: (q?: string, page = 1, page_size = 20) =>
    api<Page<JobSummary>>("/jobs", { query: { q, page, page_size } }),
  get: (id: string) => api<JobDetail>(`/jobs/${id}`),
  createFromText: (body: { text: string; title?: string; company_name?: string }) =>
    api<JobSummary>("/jobs", { method: "POST", json: body }),
  upload: (file: File, onProgress?: (f: number) => void) => {
    const form = new FormData();
    form.append("file", file);
    return upload<JobSummary>("/jobs/upload", form, onProgress);
  },
  update: (id: string, body: UpdateJobRequest) =>
    api<JobDetail>(`/jobs/${id}`, { method: "PATCH", json: body }),
  replaceRequirements: (id: string, requirements: RequirementInput[]) =>
    api<JobDetail>(`/jobs/${id}/requirements`, { method: "PUT", json: { requirements } }),
  retry: (id: string) => api<JobSummary>(`/jobs/${id}/retry`, { method: "POST" }),
  remove: (id: string) => api<void>(`/jobs/${id}`, { method: "DELETE" }),
};

export const analyses = {
  list: (params: { page?: number; page_size?: number; status?: AnalysisStatus }) =>
    api<Page<AnalysisListItem>>("/analyses", { query: params }),
  get: (id: string) => api<AnalysisDetailResponse>(`/analyses/${id}`),
  create: (
    body: { resume_version_id: string; job_description_id: string; force?: boolean },
    idempotencyKey: string,
  ) =>
    api<AnalysisSummary>("/analyses", {
      method: "POST",
      json: body,
      headers: { "Idempotency-Key": idempotencyKey },
    }),
  rerun: (id: string) => api<AnalysisSummary>(`/analyses/${id}/rerun`, { method: "POST" }),
  retry: (id: string) => api<AnalysisSummary>(`/analyses/${id}/retry`, { method: "POST" }),
  remove: (id: string) => api<void>(`/analyses/${id}`, { method: "DELETE" }),
  compare: (ids: string[]) => api<CompareResponse>("/analyses/compare", { query: { ids } }),
  skillGaps: (id: string) => api<SkillGapReportResponse>(`/analyses/${id}/skill-gaps`),
  downloadReport: (id: string, format: "pdf" | "md" | "json") =>
    download(`/analyses/${id}/report`, `analysis-${id}.${format}`, { format }),
  downloadSkillGaps: (id: string) =>
    download(`/analyses/${id}/skill-gaps/report`, `skill-gaps-${id}.pdf`),
};

export const roadmaps = {
  list: (page = 1, page_size = 20) =>
    api<Page<RoadmapSummary>>("/roadmaps", { query: { page, page_size } }),
  get: (id: string) => api<RoadmapDetailResponse>(`/roadmaps/${id}`),
  create: (analysis_id: string, title?: string) =>
    api<RoadmapDetailResponse>("/roadmaps", { method: "POST", json: { analysis_id, title } }),
  remove: (id: string) => api<void>(`/roadmaps/${id}`, { method: "DELETE" }),
  addMilestone: (id: string, body: CreateMilestoneRequest) =>
    api<MilestoneResponse>(`/roadmaps/${id}/milestones`, { method: "POST", json: body }),
  updateMilestone: (id: string, milestoneId: string, body: UpdateMilestoneRequest) =>
    api<MilestoneResponse>(`/roadmaps/${id}/milestones/${milestoneId}`, {
      method: "PATCH",
      json: body,
    }),
  removeMilestone: (id: string, milestoneId: string) =>
    api<void>(`/roadmaps/${id}/milestones/${milestoneId}`, { method: "DELETE" }),
  downloadReport: (id: string) => download(`/roadmaps/${id}/report`, `roadmap-${id}.pdf`),
};

export interface QuestionQuery {
  analysis_id?: string;
  category?: QuestionCategory[];
  difficulty?: Difficulty;
  saved?: boolean;
  completed?: boolean;
  q?: string;
  page?: number;
  page_size?: number;
}

export const interviews = {
  categories: () => api<CategoryResponse[]>("/interviews/categories"),
  generate: (body: GenerateQuestionsRequest) =>
    api<GenerateQuestionsResponse>("/interviews/questions/generate", {
      method: "POST",
      json: body,
      timeoutMs: AI_TIMEOUT_MS,
    }),
  questions: (query: QuestionQuery) =>
    api<QuestionPage>("/interviews/questions", { query: { ...query } }),
  updateQuestion: (id: string, body: { is_saved?: boolean; is_completed?: boolean }) =>
    api<QuestionResponse>(`/interviews/questions/${id}`, { method: "PATCH", json: body }),
  removeQuestion: (id: string) => api<void>(`/interviews/questions/${id}`, { method: "DELETE" }),
  createSession: (body: CreateSessionRequest) =>
    api<SessionDetailResponse>("/interviews/sessions", {
      method: "POST",
      json: body,
      timeoutMs: AI_TIMEOUT_MS,
    }),
  sessions: (params: {
    status?: SessionStatus;
    category?: QuestionCategory;
    page?: number;
    page_size?: number;
  }) => api<Page<SessionSummaryResponse>>("/interviews/sessions", { query: params }),
  session: (id: string) => api<SessionDetailResponse>(`/interviews/sessions/${id}`),
  answer: (id: string, responseId: string, answer: string) =>
    api<SessionDetailResponse>(`/interviews/sessions/${id}/responses/${responseId}/answer`, {
      method: "POST",
      json: { answer },
      timeoutMs: AI_TIMEOUT_MS,
    }),
  skip: (id: string, responseId: string) =>
    api<SessionDetailResponse>(`/interviews/sessions/${id}/responses/${responseId}/skip`, {
      method: "POST",
    }),
  retryEvaluation: (id: string, responseId: string) =>
    api<SessionDetailResponse>(
      `/interviews/sessions/${id}/responses/${responseId}/retry-evaluation`,
      { method: "POST", timeoutMs: AI_TIMEOUT_MS },
    ),
  finish: (id: string) =>
    api<SessionDetailResponse>(`/interviews/sessions/${id}/finish`, { method: "POST" }),
  removeSession: (id: string) => api<void>(`/interviews/sessions/${id}`, { method: "DELETE" }),
  compare: (ids: string[]) =>
    api<CompareSessionsResponse>("/interviews/sessions/compare", { query: { ids } }),
  analytics: () => api<AnalyticsResponse>("/interviews/analytics"),
  downloadReport: (id: string) =>
    download(`/interviews/sessions/${id}/report`, `interview-${id}.pdf`),
};
