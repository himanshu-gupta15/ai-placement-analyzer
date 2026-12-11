"""Acceptance run of the complete user workflow against a running local deployment.

    uv run python scripts/acceptance.py [--report out.json] [--compose-dir ..]

Drives the 28 workflow steps through the public API (the same calls the frontend
makes), then checks the *results* in the database: rows, vectors, offsets, scores,
deletions. A second account checks that nothing of the first is reachable.

Safety: it creates two throwaway accounts and deletes them at the end; its own
database connection is read-only. It refuses to run unless the API, Mailpit and the
database are on localhost, so it can never touch production data.

Exit code 0 only if every step passed.
"""

# Script, not app code: long evidence strings; table names in SQL are module constants;
# the password is for throwaway local accounts.
# ruff: noqa: E501, S105, S607, S608, RUF001

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import psycopg
from dotenv import dotenv_values

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
PASSWORD = "Violet-Harbor-Lantern-93"
JOB_TEXT = """Backend Software Engineer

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
- Write tests and review code"""
ANSWER = (
    "I would design the API with FastAPI and PostgreSQL, add indexes for the hot queries, "
    "cache reads in Redis and write integration tests. For example, in my last project I "
    "reduced latency by batching queries and measuring p95 before and after the change."
)
# Tables whose rows belong to a user (checked empty after account deletion).
USER_TABLES = (
    "resumes",
    "resume_versions",
    "resume_sections",
    "job_descriptions",
    "job_requirements",
    "document_chunks",
    "document_processing_errors",
    "analyses",
    "skill_matches",
    "skill_gaps",
    "recommendations",
    "roadmaps",
    "roadmap_milestones",
    "interview_questions",
    "interview_sessions",
    "interview_responses",
    "refresh_tokens",
    "email_verification_tokens",
    "password_reset_tokens",
)


class AcceptanceError(AssertionError):
    pass


def check(condition: object, message: str) -> None:
    if not condition:
        raise AcceptanceError(message)


@dataclass
class Result:
    number: int
    name: str
    passed: bool
    evidence: str
    seconds: float


@dataclass
class Account:
    """One user with its own cookie jar (httpx won't send Secure cookies over http)."""

    api: str
    email: str
    jar: dict[str, str] = field(default_factory=dict)
    client: httpx.Client = field(default_factory=lambda: httpx.Client(timeout=60))

    def call(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = dict(kwargs.pop("headers", {}) or {})
        if self.jar:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.jar.items())
        if method.upper() not in {"GET", "HEAD"}:
            token = self.jar.get("__Secure-csrf_token") or self.jar.get("csrf_token")
            if token:
                headers["X-CSRF-Token"] = token
        response = self.client.request(method, f"{self.api}{path}", headers=headers, **kwargs)
        # Read Set-Cookie directly: httpx's jar silently drops expired (cleared) cookies.
        for header in response.headers.get_list("set-cookie"):
            name, _, rest = header.partition("=")
            value, *attrs = rest.split(";")
            cleared = not value.strip('"') or any(a.strip().lower() == "max-age=0" for a in attrs)
            if cleared:
                self.jar.pop(name.strip(), None)
            else:
                self.jar[name.strip()] = value
        return response

    def ok(self, method: str, path: str, expected: int = 200, **kwargs: Any) -> Any:
        response = self.call(method, path, **kwargs)
        check(
            response.status_code == expected,
            f"{method} {path}: expected {expected}, got {response.status_code} "
            f"{response.text[:300]}",
        )
        if response.status_code == 204 or not response.content:
            return None
        if response.headers.get("content-type", "").startswith("application/json"):
            return response.json()
        return response

    def wait(self, path: str, done: Callable[[Any], bool], timeout_s: float = 240) -> Any:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            body = self.ok("GET", path)
            if done(body):
                return body
            time.sleep(1)
        raise AcceptanceError(f"timed out waiting for {path}")


class Acceptance:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.results: list[Result] = []
        self.api = args.api.rstrip("/")
        self.mailpit = args.mailpit.rstrip("/")
        self.db = psycopg.connect(args.database_url, autocommit=True)
        self.db.execute("SET default_transaction_read_only = on")
        run = uuid.uuid4().hex[:8]
        self.a = Account(self.api, f"acceptance-a-{run}@example.com")
        self.b = Account(self.api, f"acceptance-b-{run}@example.com")
        self.state: dict[str, Any] = {}
        self.resume_bytes = Path(args.resume).read_bytes()

    # ---------------------------------------------------------------- helpers

    def sql(self, query: str, *params: Any) -> list[tuple[Any, ...]]:
        return self.db.execute(query, params).fetchall()

    def one(self, query: str, *params: Any) -> Any:
        rows = self.sql(query, *params)
        return rows[0][0] if rows else None

    def step(self, number: int, name: str, fn: Callable[[], str]) -> None:
        started = time.monotonic()
        try:
            evidence = fn()
            passed = True
        except Exception as exc:  # recorded, and the run stops: later steps depend on it
            evidence = f"{type(exc).__name__}: {exc}"
            passed = False
        result = Result(number, name, passed, evidence, round(time.monotonic() - started, 2))
        self.results.append(result)
        mark = "PASS" if passed else "FAIL"
        print(f"{number:>2}. [{mark}] {name} ({result.seconds}s)\n      {evidence}", flush=True)
        if not passed:
            raise AcceptanceError(f"step {number} failed")

    def mail_token(self, email: str, pattern: str) -> str:
        for _ in range(30):
            search = httpx.get(
                f"{self.mailpit}/api/v1/search", params={"query": f'to:"{email}"'}, timeout=10
            ).json()
            for message in search.get("messages", []):
                text = httpx.get(
                    f"{self.mailpit}/api/v1/message/{message['ID']}", timeout=10
                ).json()["Text"]
                match = re.search(pattern, text)
                if match:
                    return match.group(1)
            time.sleep(1)
        raise AcceptanceError(f"no email matching {pattern!r} for {email}")

    def register_verify_login(self, account: Account) -> str:
        account.ok(
            "POST",
            "/auth/register",
            202,
            json={"email": account.email, "password": PASSWORD, "full_name": "Acceptance User"},
        )
        token = self.mail_token(account.email, r"verify-email\?token=([\w.-]+)")
        account.ok("POST", "/auth/verify-email", json={"token": token})
        account.ok("POST", "/auth/login", json={"email": account.email, "password": PASSWORD})
        return str(account.ok("GET", "/users/me")["id"])

    def _setup_b(self) -> str:
        return f"user B {self.register_verify_login(self.b)} registered, verified, logged in"

    # ---------------------------------------------------------------- the 28 steps

    def s01_register(self) -> str:
        a = self.a
        a.ok(
            "POST",
            "/auth/register",
            202,
            json={"email": a.email, "password": PASSWORD, "full_name": "Acceptance User"},
        )
        row = self.sql("SELECT id, is_verified FROM users WHERE email = %s", a.email)
        check(len(row) == 1 and row[0][1] is False, "user row must exist, unverified")
        self.state["user_id"] = row[0][0]
        # By design (docs/AUTH.md) an unverified user may sign in, but every document
        # feature answers 403 EMAIL_NOT_VERIFIED until the email is verified.
        a.ok("POST", "/auth/login", json={"email": a.email, "password": PASSWORD})
        blocked = a.call(
            "POST", "/resumes", files={"file": ("x.pdf", self.resume_bytes, "application/pdf")}
        )
        check(
            blocked.status_code == 403 and "EMAIL_NOT_VERIFIED" in blocked.text,
            f"upload before verification must be 403 EMAIL_NOT_VERIFIED: {blocked.status_code}",
        )
        a.ok("POST", "/auth/logout", 204)
        return "user row created unverified; upload before verification refused (403 EMAIL_NOT_VERIFIED)"

    def s02_verify(self) -> str:
        token = self.mail_token(self.a.email, r"verify-email\?token=([\w.-]+)")
        self.a.ok("POST", "/auth/verify-email", json={"token": token})
        verified = self.one("SELECT is_verified FROM users WHERE id = %s", self.state["user_id"])
        check(verified is True, "users.is_verified must be true")
        used = self.one(
            "SELECT used_at IS NOT NULL FROM email_verification_tokens WHERE user_id = %s",
            self.state["user_id"],
        )
        check(used is True, "verification token must be marked used")
        return "token from Mailpit accepted; users.is_verified=true; token marked used"

    def s03_login(self) -> str:
        a = self.a
        a.ok("POST", "/auth/login", json={"email": a.email, "password": PASSWORD})
        check(
            {"__Secure-access_token", "__Secure-refresh_token", "__Secure-csrf_token"}
            <= set(a.jar),
            f"session cookies missing: {sorted(a.jar)}",
        )
        me = a.ok("GET", "/users/me")
        check(me["email"] == a.email, "/users/me must return the logged-in user")
        no_csrf = a.client.patch(
            f"{self.api}/users/me",
            json={"full_name": "x"},
            headers={"Cookie": "; ".join(f"{k}={v}" for k, v in a.jar.items())},
        )
        check(
            no_csrf.status_code == 403,
            f"write without CSRF header must be 403: {no_csrf.status_code}",
        )
        return "3 __Secure- cookies issued; /users/me correct; write without X-CSRF-Token refused (403)"

    def s04_upload(self) -> str:
        body = self.a.ok(
            "POST",
            "/resumes",
            202,
            files={"file": ("acceptance_resume.pdf", self.resume_bytes, "application/pdf")},
        )
        self.state["resume_id"] = body["resume_id"]
        self.state["version_id"] = body["version"]["id"]
        sha = hashlib.sha256(self.resume_bytes).hexdigest()
        stored = self.one(
            "SELECT sha256 FROM resume_versions WHERE id = %s", self.state["version_id"]
        )
        check(stored == sha, "stored sha256 must equal the uploaded bytes' sha256")
        return f"resume {body['resume_id']} created; sha256 matches upload ({sha[:12]}…)"

    def s05_extract_resume(self) -> str:
        path = f"/resumes/{self.state['resume_id']}/versions/{self.state['version_id']}"
        version = self.a.wait(path, lambda v: v["processing"]["status"] in {"completed", "failed"})
        check(
            version["processing"]["status"] == "completed", f"processing: {version['processing']}"
        )
        sections = version["sections"]
        check(len(sections) >= 3, f"expected several sections, got {len(sections)}")
        parsed = version["parsed"] or {}
        skills = parsed.get("technical_skills") or []
        check(skills, "no technical skills extracted")
        text = self.one(
            "SELECT normalized_text FROM resume_versions WHERE id = %s", self.state["version_id"]
        )
        check(text and len(text) > 200, "normalized text must be stored")
        # Extraction output is only kept with evidence that really is in the resume.
        for skill in skills:
            ev = skill.get("evidence") or {}
            if ev.get("quote"):
                check(
                    text[ev["char_start"] : ev["char_end"]] == ev["quote"],
                    f"skill {skill['name']!r}: evidence is not the resume text at its offsets",
                )
        self.state["resume_text"] = text
        kinds = sorted({s["section_type"] for s in sections})
        names = ", ".join(s["name"] for s in skills[:6])
        return (
            f"{len(sections)} sections ({', '.join(kinds)}); {len(skills)} technical skills "
            f"({names}, ...), each quote found at its offsets; {len(text)} chars"
        )

    def s06_create_jd(self) -> str:
        job = self.a.ok(
            "POST", "/jobs", 202, json={"text": JOB_TEXT, "title": "Backend Software Engineer"}
        )
        self.state["job_id"] = job["id"]
        owner = self.one("SELECT user_id FROM job_descriptions WHERE id = %s", job["id"])
        check(owner == self.state["user_id"], "job must belong to the user")
        return f"job {job['id']} stored for the user"

    def s07_extract_requirements(self) -> str:
        job = self.a.wait(
            f"/jobs/{self.state['job_id']}",
            lambda j: j["processing"]["status"] in {"completed", "failed"},
        )
        check(job["processing"]["status"] == "completed", f"processing: {job['processing']}")
        reqs = job["requirements"]
        texts = " | ".join(r["text"] for r in reqs).lower()
        check(len(reqs) >= 4, f"expected >= 4 requirements, got {len(reqs)}")
        for needle in ("python", "postgresql", "docker"):
            check(needle in texts, f"requirement mentioning {needle!r} missing")
        for r in reqs:
            if r.get("evidence") and r["evidence"].get("quote"):
                check(
                    r["evidence"]["quote"].strip("•- ").lower()[:20] in JOB_TEXT.lower(),
                    f"requirement evidence not from the JD: {r['evidence']['quote']!r}",
                )
        return f"{len(reqs)} requirements, each quoting the JD; includes Python, PostgreSQL, Docker"

    def s08_embeddings(self) -> str:
        rv = f"/resumes/{self.state['resume_id']}/versions/{self.state['version_id']}"
        self.a.wait(rv, lambda v: (v.get("indexing") or {}).get("status") == "completed")
        self.a.wait(
            f"/jobs/{self.state['job_id']}",
            lambda j: (j.get("indexing") or {}).get("status") == "completed",
        )
        counts = self.sql(
            "SELECT document_type, count(*), count(embedding) FROM document_chunks "
            "WHERE user_id = %s GROUP BY document_type",
            self.state["user_id"],
        )
        by_type = {t: (n, e) for t, n, e in counts}
        check(set(by_type) == {"resume", "job_description"}, f"chunks by type: {by_type}")
        for t, (n, e) in by_type.items():
            check(n > 0 and n == e, f"every {t} chunk needs an embedding ({e}/{n})")
        return f"chunks with embeddings: {by_type}"

    def s09_pgvector(self) -> str:
        dim = int(self.args.embedding_dim)
        rows = self.sql(
            "SELECT DISTINCT vector_dims(embedding), embedding_dim, embedding_model, "
            "pg_typeof(embedding)::text FROM document_chunks WHERE user_id = %s",
            self.state["user_id"],
        )
        check(len(rows) == 1, f"one embedding shape expected, got {rows}")
        dims, declared, model, typ = rows[0]
        check(typ == "vector" and dims == declared == dim, f"vector shape {rows[0]} != {dim}")
        nearest = self.one(
            "SELECT count(*) FROM (SELECT id FROM document_chunks WHERE user_id = %s "
            "ORDER BY embedding <=> (SELECT embedding FROM document_chunks WHERE user_id = %s "
            "LIMIT 1) LIMIT 3) t",
            self.state["user_id"],
            self.state["user_id"],
        )
        check(nearest == 3, "a cosine-distance query over the user's vectors must work")
        return f"pgvector column type=vector, dims={dims} (model {model}); cosine KNN query ok"

    def s10_retrieve(self) -> str:
        body = self.a.ok(
            "POST", "/search", json={"query": "Python FastAPI PostgreSQL experience", "top_k": 5}
        )
        results = body["results"]
        check(results, "retrieval returned nothing")
        own = {
            str(r[0])
            for r in self.sql(
                "SELECT id FROM document_chunks WHERE user_id = %s", self.state["user_id"]
            )
        }
        ids = {r["source"]["chunk_id"] for r in results}
        check(ids <= own, "retrieval returned chunks the user does not own")
        hit = results[0]
        text = self.state["resume_text"] if hit["source"]["document_type"] == "resume" else None
        if text is not None:
            s, e = hit["source"]["char_start"], hit["source"]["char_end"]
            check(text[s:e].strip()[:40] in hit["content"], "chunk offsets must point at its text")
        return (
            f"{len(results)} results, all owned by the user; methods {sorted({m for r in results for m in r['methods']})}; "
            f"degraded={body['degraded']}"
        )

    def s11_analysis(self) -> str:
        created = self.a.ok(
            "POST",
            "/analyses",
            202,
            json={
                "resume_version_id": self.state["version_id"],
                "job_description_id": self.state["job_id"],
            },
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        aid = created["id"]
        detail = self.a.wait(
            f"/analyses/{aid}", lambda d: d["status"] in {"completed", "failed"}, timeout_s=300
        )
        check(
            detail["status"] == "completed", f"analysis: {detail['status']} {detail['error_code']}"
        )
        self.state["analysis_id"] = aid
        self.state["analysis"] = detail
        # Each graph stage persists its output: matches (match/evidence nodes), gaps and
        # recommendations (insight nodes), narrative (summary node).
        rows = {
            t: self.one(f"SELECT count(*) FROM {t} WHERE analysis_id = %s", aid)
            for t in ("skill_matches", "skill_gaps", "recommendations")
        }
        check(rows["skill_matches"] > 0 and rows["recommendations"] > 0, f"graph outputs: {rows}")
        narrative = detail["score_breakdown"].get("narrative") or {}
        check(detail["summary"] and narrative.get("summary"), "summary node output missing")
        # Checkpoints hold resume excerpts, so they are deleted on completion (docs/ANALYSIS.md).
        checkpoints = self.one(
            "SELECT count(*) FROM langgraph.checkpoints WHERE thread_id = %s", str(aid)
        )
        check(checkpoints == 0, f"{checkpoints} checkpoints left after completion")
        return (
            f"analysis {aid} completed (final step {detail['progress_step']}); rows {rows}; "
            f"narrative source {narrative.get('source')}; checkpoints cleaned up; "
            f"degraded steps: {detail['degraded_steps'] or 'none'}"
        )

    def s12_score(self) -> str:
        detail = self.state["analysis"]
        components = detail["score_breakdown"]["components"]
        recomputed = sum(c["effective_weight"] * c["score"] for c in components if c["evaluable"])
        check(
            abs(recomputed - detail["overall_score"]) <= 0.05,
            f"overall {detail['overall_score']} != Σ weight×score {recomputed:.2f}",
        )
        check(
            abs(sum(c["effective_weight"] for c in components if c["evaluable"]) - 100) < 0.01,
            "effective weights must sum to 100",
        )
        rerun = self.a.ok(
            "POST",
            "/analyses",
            202,
            json={
                "resume_version_id": self.state["version_id"],
                "job_description_id": self.state["job_id"],
                "force": True,
            },
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        again = self.a.wait(
            f"/analyses/{rerun['id']}", lambda d: d["status"] in {"completed", "failed"}, 300
        )
        check(again["id"] != detail["id"], "force=true must create a new run")
        check(
            again["overall_score"] == detail["overall_score"],
            "same inputs must give the same score",
        )
        check(
            again["reproducibility"]["input_hash"] == detail["reproducibility"]["input_hash"],
            "input hash must match",
        )
        self.state["rerun_id"] = again["id"]
        return (
            f"overall {detail['overall_score']} = Σ effective_weight×score ({recomputed:.2f}); "
            f"independent re-run gave {again['overall_score']} (scoring {detail['reproducibility']['scoring_version']})"
        )

    def s13_evidence(self) -> str:
        text = self.state["resume_text"]
        checked = 0
        for skill in self.state["analysis"]["skills"]:
            for ev in skill["evidence"]:
                if ev.get("verified"):
                    span = text[ev["char_start"] : ev["char_end"]]
                    check(
                        span == ev["quote"],
                        f"evidence for {skill['skill']} is not the resume text at its offsets",
                    )
                    checked += 1
        check(checked > 0, "no verified evidence to check")
        matched = [s for s in self.state["analysis"]["skills"] if s["status"] == "matched"]
        check(all(s["evidence"] for s in matched), "every matched skill needs evidence")
        return f"{checked} verified quotes equal the stored resume text at their offsets; all {len(matched)} matches have evidence"

    def s14_recommendations(self) -> str:
        recs = self.state["analysis"]["recommendations"]
        check(recs, "no recommendations")
        for r in recs:
            check(r["title"].strip() and r["detail"].strip(), "empty recommendation")
        missing = {s["skill"] for s in self.state["analysis"]["skills"] if s["status"] == "missing"}
        related = {r["related_skill"] for r in recs if r["related_skill"]}
        check(not missing or related & missing, "recommendations must address missing skills")
        return f"{len(recs)} recommendations; addressed missing skills: {sorted(related & missing) or 'none missing'}"

    def s15_skill_gaps(self) -> str:
        report = self.a.ok("GET", f"/analyses/{self.state['analysis_id']}/skill-gaps")
        skills = {s["skill"]: s["status"] for s in self.state["analysis"]["skills"]}
        missing_req = {g["skill"] for g in report["missing_required"]}
        for skill in missing_req:
            check(skills.get(skill) == "missing", f"gap {skill} is not a missing skill")
        existing = {e["skill"] for e in report["existing_skills"]}
        check(existing, "existing skills must be listed")
        check(report["disclaimer"], "skill-gap report must carry its disclaimer")
        return (
            f"existing {len(existing)}, missing required {sorted(missing_req)}, "
            f"partial {len(report['partial'])}; consistent with the analysis"
        )

    def s16_roadmap(self) -> str:
        roadmap = self.a.ok(
            "POST", "/roadmaps", 201, json={"analysis_id": self.state["analysis_id"]}
        )
        check(roadmap["milestones"], "roadmap has no milestones")
        check(
            roadmap["completed"] == 0 and roadmap["total"] == len(roadmap["milestones"]), "counts"
        )
        self.state["roadmap"] = roadmap
        return f"roadmap {roadmap['id']} with {roadmap['total']} milestones, {roadmap['estimated_hours_total']} h"

    def s17_milestone(self) -> str:
        roadmap = self.state["roadmap"]
        first = roadmap["milestones"][0]
        self.a.ok(
            "PATCH",
            f"/roadmaps/{roadmap['id']}/milestones/{first['id']}",
            json={"status": "completed"},
        )
        after = self.a.ok("GET", f"/roadmaps/{roadmap['id']}")
        check(after["completed"] == 1, f"completed count {after['completed']}")
        check(after["progress"] and after["progress"] > 0, "progress must increase")
        stored = self.one(
            "SELECT status, completed_at IS NOT NULL FROM roadmap_milestones WHERE id = %s",
            first["id"],
        )
        check(stored == "completed", f"milestone row status {stored}")
        return f"milestone '{first['title'][:40]}' completed; progress {after['progress']}; hours left {after['estimated_hours_remaining']}"

    def s18_questions(self) -> str:
        body = self.a.ok(
            "POST",
            "/interviews/questions/generate",
            201,
            json={"analysis_id": self.state["analysis_id"], "count": 5},
        )
        check(body["created"] >= 1, f"created {body['created']}")
        for q in body["questions"]:
            check(q["question"].strip().endswith("?") or len(q["question"]) > 20, "bad question")
            check(q["analysis_id"] == self.state["analysis_id"], "question not tied to analysis")
        return (
            f"{body['created']} questions (sources {body['sources']}, degraded={body['degraded']})"
        )

    def s19_start_interview(self) -> str:
        session = self.a.ok(
            "POST",
            "/interviews/sessions",
            201,
            json={"analysis_id": self.state["analysis_id"], "duration_minutes": 30},
        )
        check(session["status"] == "active" and session["current"], "session must be active")
        self.state["session"] = session
        return (
            f"session {session['id']} active; {session['progress']['planned_questions']} planned, "
            f"up to {session['progress']['max_follow_ups']} follow-ups"
        )

    def _thorough_answer(self, question: str) -> str:
        """An answer that addresses the question's expected concepts with an example, the
        way a prepared candidate would (the evaluator asks follow-ups on solid answers)."""
        library = self.a.ok("GET", "/interviews/questions", params={"page_size": 100})
        items = library["items"] if isinstance(library, dict) else library
        concepts = next((q["expected_concepts"] for q in items if q["question"] == question), [])
        if not concepts:
            return ANSWER
        return (
            f"{ANSWER} On this question specifically: "
            + " ".join(f"I would explain {c} and how I applied {c} in practice." for c in concepts)
            + " For example, I measured the result before and after and documented the trade-offs."
        )

    def _answer_current(self, thorough: bool = False) -> dict[str, Any]:
        """Answer the session's current question; keeps the latest session state."""
        session = self.state["session"]
        current = session["current"]
        text = self._thorough_answer(current["question"]) if thorough else ANSWER
        updated: dict[str, Any] = self.a.ok(
            "POST",
            f"/interviews/sessions/{session['id']}/responses/{current['response_id']}/answer",
            json={"answer": text},
        )
        self.state["session"] = updated
        return updated

    def s20_submit_answers(self) -> str:
        session = self._answer_current()
        self.state["session"] = session
        answered = session["answered"][-1]
        check(answered["status"] == "evaluated", f"answer status {answered['status']}")
        scores = [v for v in answered["criterion_scores"].values() if v is not None]
        check(scores and all(0 <= v <= 10 for v in scores), f"criterion scores {scores}")
        stored = self.one(
            "SELECT answer_text FROM interview_responses WHERE id = %s", answered["response_id"]
        )
        check(stored == ANSWER, "answer must be stored verbatim")
        return f"answer stored and evaluated: overall {answered['overall_score']} (0-10), source {answered['evaluation_source']}"

    def s21_follow_up(self) -> str:
        session = self.state["session"]
        for _ in range(12):
            if session["current"] and session["current"]["kind"] == "follow_up":
                break
            if not session["current"]:
                break
            session = self._answer_current(thorough=True)
        self.state["session"] = session
        check(
            session["current"] and session["current"]["kind"] == "follow_up",
            "no follow-up question was asked",
        )
        parent = self.one(
            "SELECT parent_response_id FROM interview_responses WHERE id = %s",
            session["current"]["response_id"],
        )
        check(parent is not None, "follow-up must link to its parent answer")
        question = session["current"]["question"]
        session = self._answer_current()
        self.state["session"] = session
        answered = next(a for a in session["answered"] if a["kind"] == "follow_up")
        check(answered["status"] == "evaluated", "follow-up answer must be evaluated")
        return f"follow-up asked ({question[:60]!r}…), linked to its parent, answered and evaluated"

    def s22_feedback(self) -> str:
        session = self.state["session"]
        for answered in session["answered"]:
            if answered["status"] == "evaluated":
                check(answered["feedback"].strip(), "empty feedback")
                check(
                    answered["strengths"] or answered["improvements"], "no strengths/improvements"
                )
        while session["current"]:
            session = self._answer_current()
        if session["status"] != "completed":
            session = self.a.ok("POST", f"/interviews/sessions/{session['id']}/finish")
        check(session["status"] == "completed", f"session status {session['status']}")
        check(session["summary"], "a finished session needs a summary")
        self.state["session"] = session
        return f"feedback on every evaluated answer; session completed with overall {session['overall']}"

    def s23_history(self) -> str:
        page = self.a.ok("GET", "/interviews/sessions")
        mine = [s for s in page["items"] if s["id"] == self.state["session"]["id"]]
        check(mine and mine[0]["status"] == "completed", "session missing from history")
        stored = self.one(
            "SELECT count(*) FROM interview_responses WHERE session_id = %s AND answer_text IS NOT NULL",
            self.state["session"]["id"],
        )
        check(stored == len(self.state["session"]["answered"]), "every answer must be stored")
        return f"history lists the session (overall {mine[0]['overall']}); {stored} answers stored"

    def s24_pdfs(self) -> str:
        sizes = {}
        for name, path in {
            "analysis": f"/analyses/{self.state['analysis_id']}/report?format=pdf",
            "skill_gaps": f"/analyses/{self.state['analysis_id']}/skill-gaps/report?format=pdf",
            "roadmap": f"/roadmaps/{self.state['roadmap']['id']}/report?format=pdf",
            "interview": f"/interviews/sessions/{self.state['session']['id']}/report?format=pdf",
        }.items():
            response = self.a.call("GET", path)
            check(response.status_code == 200, f"{name} report: {response.status_code}")
            check(response.headers["content-type"].startswith("application/pdf"), f"{name} type")
            check(response.content.startswith(b"%PDF-"), f"{name} is not a PDF")
            check(len(response.content) > 1500, f"{name} PDF too small")
            check(
                "attachment" in response.headers.get("content-disposition", ""),
                f"{name} disposition",
            )
            sizes[name] = len(response.content)
        self.state["pdf_sizes"] = sizes
        return f"4 PDFs generated: {sizes} bytes"

    def s25_download(self) -> str:
        response = self.a.call(
            "GET", f"/resumes/{self.state['resume_id']}/versions/{self.state['version_id']}/file"
        )
        check(response.status_code == 200, f"download {response.status_code}")
        check(response.content == self.resume_bytes, "downloaded file differs from the upload")
        other = self.b.call(
            "GET", f"/resumes/{self.state['resume_id']}/versions/{self.state['version_id']}/file"
        )
        check(other.status_code == 404, f"another user's download must be 404: {other.status_code}")
        return "original file downloaded byte-identical; another user gets 404"

    def s26_delete_resume(self) -> str:
        rid = self.state["resume_id"]
        refused = self.a.call("DELETE", f"/resumes/{rid}")
        check(
            refused.status_code == 409,
            f"delete while analyses use it must be 409: {refused.status_code}",
        )
        storage_key = self.one(
            "SELECT storage_key FROM resume_versions WHERE id = %s", self.state["version_id"]
        )
        for aid in (self.state["analysis_id"], self.state["rerun_id"]):
            self.a.ok("DELETE", f"/analyses/{aid}", 204)
        self.a.ok("DELETE", f"/resumes/{rid}", 204)
        left = {
            t: self.one(
                f"SELECT count(*) FROM {t} WHERE resume_version_id = %s", self.state["version_id"]
            )
            for t in ("resume_sections", "document_chunks")
        }
        check(not any(left.values()), f"rows left after delete: {left}")
        check(
            self.one("SELECT count(*) FROM resumes WHERE id = %s", rid) == 0, "resume row remains"
        )
        roadmap = self.a.ok("GET", f"/roadmaps/{self.state['roadmap']['id']}")
        check(roadmap["analysis_id"] is None, "roadmap must survive with its analysis link cleared")
        pending = self.one(
            "SELECT count(*) FROM file_deletions WHERE storage_key = %s", storage_key
        )
        evidence = f"409 while in use; after deleting 2 analyses → 204; sections/chunks removed; outbox pending={pending}"
        if self.args.compose_dir:
            gone = subprocess.run(  # noqa: S603
                [
                    "docker",
                    "compose",
                    "exec",
                    "-T",
                    "backend",
                    "test",
                    "!",
                    "-e",
                    f"/data/storage/{storage_key}",
                ],
                cwd=self.args.compose_dir,
                check=False,
                capture_output=True,
            )
            check(gone.returncode == 0, "the stored file still exists")
            evidence += "; file removed from storage volume"
        check(pending == 0, "file deletion still pending")
        return evidence

    def s27_delete_account(self) -> str:
        self.a.ok("DELETE", "/users/me", 204, json={"password": PASSWORD})
        check(
            not any(k.endswith("access_token") for k in self.a.jar),
            f"cookies must be cleared: {sorted(self.a.jar)}",
        )
        self.state["account_email_sent"] = self.mail_token(
            self.a.email, r"(account has been deleted|deleted)"
        )
        return "204; session cookies cleared; confirmation email sent"

    def s28_retention(self) -> str:
        uid = self.state["user_id"]
        check(self.one("SELECT count(*) FROM users WHERE id = %s", uid) == 0, "user row remains")
        leftovers = {
            t: self.one(f"SELECT count(*) FROM {t} WHERE user_id = %s", uid) for t in USER_TABLES
        }
        check(
            not any(leftovers.values()), f"rows left: { {k: v for k, v in leftovers.items() if v} }"
        )
        threads = [str(self.state["analysis_id"]), str(self.state["rerun_id"])]
        cps = self.one(
            "SELECT count(*) FROM langgraph.checkpoints WHERE thread_id = ANY(%s)", threads
        )
        check(cps == 0, "LangGraph checkpoints must be deleted")
        audit = self.sql(
            "SELECT action FROM audit_logs WHERE resource_id = %s AND user_id IS NULL", uid
        )
        check(audit, "account deletion must leave an audit row without the user link")
        relogin = self.a.call(
            "POST", "/auth/login", json={"email": self.a.email, "password": PASSWORD}
        )
        check(relogin.status_code == 401, f"login after deletion must fail: {relogin.status_code}")
        return (
            f"0 rows in {len(USER_TABLES)} user tables and 0 checkpoints; audit kept without user link "
            f"({sorted({a[0] for a in audit})}); login refused (401)"
        )

    # ---------------------------------------------------------------- isolation

    def isolation(self) -> str:
        b, s = self.b, self.state
        paths = [
            f"/resumes/{s['resume_id']}",
            f"/resumes/{s['resume_id']}/versions/{s['version_id']}",
            f"/jobs/{s['job_id']}",
            f"/analyses/{s['analysis_id']}",
            f"/analyses/{s['analysis_id']}/skill-gaps",
            f"/analyses/{s['analysis_id']}/report?format=pdf",
            f"/roadmaps/{s['roadmap']['id']}",
            f"/interviews/sessions/{s['session']['id']}",
        ]
        for path in paths:
            code = b.call("GET", path).status_code
            check(code == 404, f"user B GET {path} → {code}")
        writes = [
            ("DELETE", f"/analyses/{s['analysis_id']}", {}),
            ("PATCH", f"/jobs/{s['job_id']}", {"json": {"title": "taken"}}),
            (
                "POST",
                "/analyses",
                {
                    "json": {
                        "resume_version_id": s["version_id"],
                        "job_description_id": s["job_id"],
                    },
                    "headers": {"Idempotency-Key": uuid.uuid4().hex},
                },
            ),
        ]
        for method, path, kw in writes:
            code = b.call(method, path, **kw).status_code
            check(code in {404, 422}, f"user B {method} {path} → {code}")
        hits = b.ok("POST", "/search", json={"query": "Python FastAPI PostgreSQL", "top_k": 10})
        check(not hits["results"], "user B's search must not see user A's chunks")
        lists = {p: b.ok("GET", p) for p in ("/resumes", "/jobs", "/analyses", "/roadmaps")}
        for p, body in lists.items():
            items = body["items"] if isinstance(body, dict) else body
            check(not items, f"user B's {p} must be empty")
        return f"user B: {len(paths)} reads → 404, {len(writes)} writes refused, search and 4 lists empty"

    # ---------------------------------------------------------------- run

    def run(self) -> bool:
        steps = [
            (1, "Register", self.s01_register),
            (2, "Verify email", self.s02_verify),
            (3, "Log in", self.s03_login),
            (4, "Upload resume PDF", self.s04_upload),
            (5, "Extract resume information", self.s05_extract_resume),
            (6, "Create job description", self.s06_create_jd),
            (7, "Extract job requirements", self.s07_extract_requirements),
            (8, "Generate embeddings", self.s08_embeddings),
            (9, "Store embeddings in pgvector", self.s09_pgvector),
            (10, "Retrieve context", self.s10_retrieve),
            (11, "Run LangGraph analysis", self.s11_analysis),
            (12, "Deterministic score", self.s12_score),
            (13, "Validate evidence", self.s13_evidence),
            (14, "Recommendations", self.s14_recommendations),
            (15, "Skill gaps", self.s15_skill_gaps),
            (16, "Create roadmap", self.s16_roadmap),
            (17, "Complete a milestone", self.s17_milestone),
            (18, "Generate interview questions", self.s18_questions),
            (19, "Start mock interview", self.s19_start_interview),
            (20, "Submit answers", self.s20_submit_answers),
            (21, "Follow-up question", self.s21_follow_up),
            (22, "Feedback", self.s22_feedback),
            (23, "Interview history saved", self.s23_history),
            (24, "Generate PDF reports", self.s24_pdfs),
            (25, "Download files", self.s25_download),
            (26, "Delete resume", self.s26_delete_resume),
            (27, "Delete account", self.s27_delete_account),
            (28, "Verify deletion and retention", self.s28_retention),
        ]
        try:
            self.step(0, "Second account for isolation checks", self._setup_b)
            for number, name, fn in steps:
                if number == 26:  # isolation needs A's data, so it runs before deletion
                    self.step(0, "Cross-user isolation (second account)", self.isolation)
                self.step(number, name, fn)
        except AcceptanceError:
            pass
        finally:
            if self.b.jar:
                self.b.call("DELETE", "/users/me", json={"password": PASSWORD})
            if any(r.number == 27 and r.passed for r in self.results) is False and self.a.jar:
                self.a.call("DELETE", "/users/me", json={"password": PASSWORD})
        return all(r.passed for r in self.results) and len(self.results) == 30


def _require_local(name: str, url: str) -> None:
    host = urlparse(url.replace("postgresql+asyncpg", "postgresql")).hostname
    if host not in LOCAL_HOSTS:
        sys.exit(
            f"refusing to run: {name} host {host!r} is not local (never run against production)"
        )


def main() -> int:
    env = {**dotenv_values(REPO_ROOT / ".env"), **os.environ}
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--api", default=env.get("ACCEPTANCE_API_URL", "http://localhost:8000/api/v1")
    )
    parser.add_argument("--mailpit", default=env.get("TEST_MAILPIT_URL", "http://localhost:8026"))
    parser.add_argument("--database-url", default=env.get("DATABASE_URL", ""))
    parser.add_argument("--embedding-dim", default=env.get("EMBEDDING_DIM", "1536"))
    parser.add_argument(
        "--resume",
        default=str(BACKEND_DIR / "tests/fixtures/documents/resume_standard.pdf"),
    )
    parser.add_argument("--compose-dir", help="repo root: also check files on the storage volume")
    parser.add_argument("--report", help="write the results as JSON to this path")
    args = parser.parse_args()
    for name in ("api", "mailpit", "database_url"):
        _require_local(name, getattr(args, name))
    args.database_url = args.database_url.replace("postgresql+asyncpg://", "postgresql://")

    acceptance = Acceptance(args)
    ok = acceptance.run()
    passed = sum(r.passed for r in acceptance.results)
    print(
        f"\n{passed}/{len(acceptance.results)} checks passed (28 workflow steps + 2 isolation checks)"
    )
    if args.report:
        Path(args.report).write_text(
            json.dumps([r.__dict__ for r in acceptance.results], indent=2, default=str)
        )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
