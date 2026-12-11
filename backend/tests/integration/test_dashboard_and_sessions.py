"""Dashboard summary (real rows only, user-scoped) and active-session management."""

from __future__ import annotations

import uuid

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from tests.integration.auth_helpers import STRONG_PASSWORD, login, use
from tests.integration.conftest import make_client
from tests.integration.document_helpers import verified_user
from tests.integration.test_analyses import _completed, _documents

DASHBOARD = "/api/v1/dashboard/summary"
SESSIONS = "/api/v1/users/me/sessions"


async def test_empty_dashboard_has_no_invented_numbers(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await verified_user(client, session)
    data = (await client.get(DASHBOARD)).json()
    assert all(v == 0 for v in data["counts"].values())
    assert data["average_score"] is None and data["best_score"] is None
    assert data["roadmap_progress"] is None
    assert data["recent_analyses"] == [] and data["score_history"] == []


async def test_dashboard_reflects_the_users_work_only(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    s, body = await _documents(client, session, settings, sessionmaker)
    analysis = await _completed(client, s, body, settings, sessionmaker)
    roadmap = (
        await client.post(
            "/api/v1/roadmaps", json={"analysis_id": analysis["id"]}, headers=s.headers()
        )
    ).json()
    await client.patch(
        f"/api/v1/roadmaps/{roadmap['id']}/milestones/{roadmap['milestones'][0]['id']}",
        json={"status": "completed"},
        headers=s.headers(),
    )
    data = (await client.get(DASHBOARD)).json()
    assert data["counts"]["resumes"] == 1 and data["counts"]["job_descriptions"] == 1
    assert data["counts"]["analyses"] == 1 and data["completed_analyses"] == 1
    assert data["average_score"] == round(analysis["overall_score"], 1)
    assert data["best_score"] == analysis["overall_score"]
    assert data["counts"]["milestones_completed"] == 1
    assert data["roadmap_progress"] == round(1 / roadmap["total"], 3)
    recent = data["recent_analyses"][0]
    assert recent["id"] == analysis["id"] and recent["job_title"]
    assert recent["resume_title"]
    assert [p["analysis_id"] for p in data["score_history"]] == [analysis["id"]]

    _, other = await verified_user(client, session)
    use(client, other)
    assert (await client.get(DASHBOARD)).json()["counts"]["analyses"] == 0


async def test_analysis_list_names_the_documents_used(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    s, body = await _documents(client, session, settings, sessionmaker)
    analysis = await _completed(client, s, body, settings, sessionmaker)
    detail = (await client.get(f"/api/v1/analyses/{analysis['id']}")).json()
    listed = (await client.get("/api/v1/analyses")).json()["items"]
    assert [a["id"] for a in listed] == [analysis["id"]]
    assert listed[0]["documents"] == detail["documents"]
    assert listed[0]["documents"]["resume_version_number"] == 1
    assert listed[0]["documents"]["job_title"]

    _, other = await verified_user(client, session)
    use(client, other)
    assert (await client.get("/api/v1/analyses")).json()["items"] == []


async def test_list_and_revoke_other_sessions(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession
) -> None:
    _, first = await verified_user(client, session)
    me = (await client.get("/api/v1/users/me")).json()
    async with make_client(app) as laptop:
        assert (await login(laptop, me["email"], STRONG_PASSWORD)).status_code == 200
        listed = (await client.get(SESSIONS)).json()
        assert len(listed) == 2
        current = [x for x in listed if x["current"]]
        assert len(current) == 1
        other = next(x for x in listed if not x["current"])
        assert other["ip_address"] == "203.0.113.7"  # the test transport's client address

        refused = await client.delete(f"{SESSIONS}/{current[0]['id']}", headers=first.headers())
        assert refused.status_code == 400
        assert (
            await client.delete(f"{SESSIONS}/{uuid.uuid4()}", headers=first.headers())
        ).status_code == 404
        assert (
            await client.delete(f"{SESSIONS}/{other['id']}", headers=first.headers())
        ).status_code == 204
        # The other device is signed out immediately.
        gone = await laptop.get("/api/v1/users/me")
        assert gone.status_code == 401
        assert len((await client.get(SESSIONS)).json()) == 1


async def test_cannot_revoke_another_users_session(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession
) -> None:
    _, victim = await verified_user(client, session)
    victim_session = (await client.get(SESSIONS)).json()[0]["id"]
    _, attacker = await verified_user(client, session)
    use(client, attacker)
    response = await client.delete(f"{SESSIONS}/{victim_session}", headers=attacker.headers())
    assert response.status_code == 404
    use(client, victim)
    assert (await client.get("/api/v1/users/me")).status_code == 200
