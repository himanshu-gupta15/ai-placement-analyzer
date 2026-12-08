"""Job descriptions: pasted text or files, extraction, and user review of requirements."""

from __future__ import annotations

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models import JobRequirement
from tests.document_fixtures import DOCX_MIME, PDF_MIME, fixture_bytes, job_text
from tests.integration.document_helpers import (
    JOBS,
    pending_deletions,
    run_document_jobs,
    stored_files,
    verified_user,
)


async def _paste(
    client: httpx.AsyncClient, headers: dict[str, str], **body: object
) -> httpx.Response:
    return await client.post(JOBS, json={"text": job_text(), **body}, headers=headers)


async def test_pasted_job_description_is_extracted_with_evidence(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    created = await _paste(client, s.headers())
    assert created.status_code == 202, created.text
    job = created.json()
    assert job["source"] == "paste"
    assert job["title"] is None
    assert job["processing"]["status"] in {"uploaded", "pending"}
    assert stored_files(settings) == []  # pasted text is not a file

    await run_document_jobs(settings, sessionmaker)
    detail = (await client.get(f"{JOBS}/{job['id']}")).json()
    assert detail["processing"]["status"] == "completed"
    assert detail["title"] == "Senior Backend Engineer"  # filled in from the text
    assert detail["company_name"] == "Brightpath Analytics"
    categories = {r["category"] for r in detail["requirements"]}
    assert {"required_skill", "responsibility", "preferred_skill"} <= categories
    for requirement in detail["requirements"]:
        assert requirement["source"] == "extracted"
        evidence = requirement["evidence"]
        assert evidence["quote"]
        assert evidence["char_end"] > evidence["char_start"]
    text = (await client.get(f"{JOBS}/{job['id']}", params={"include_text": "true"})).json()[
        "normalized_text"
    ]
    for requirement in detail["requirements"]:
        span = requirement["evidence"]
        assert text[span["char_start"] : span["char_end"]].casefold() == span["quote"].casefold()


async def test_user_supplied_title_and_company_are_kept(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    job = (await _paste(client, s.headers(), title="Platform role", company_name="Acme")).json()
    await run_document_jobs(settings, sessionmaker)
    detail = (await client.get(f"{JOBS}/{job['id']}")).json()
    assert (detail["title"], detail["company_name"]) == ("Platform role", "Acme")


async def test_job_description_files_are_processed_and_deleted(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    user_id, s = await verified_user(client, session)
    ids = []
    for name, mime in (("job_backend.pdf", PDF_MIME), ("job_backend.docx", DOCX_MIME)):
        response = await client.post(
            f"{JOBS}/upload",
            files={"file": (name, fixture_bytes(name), mime)},
            headers=s.headers(),
        )
        assert response.status_code == 202, response.text
        assert response.json()["source"] == "file"
        assert response.json()["original_filename"] == name
        ids.append(response.json()["id"])
    files = stored_files(settings)
    assert len(files) == 2
    assert all(f.startswith(f"users/{user_id}/jobs/") for f in files)

    await run_document_jobs(settings, sessionmaker)
    for job_id in ids:
        detail = (await client.get(f"{JOBS}/{job_id}")).json()
        assert detail["processing"]["status"] == "completed", detail["processing"]
        skills = {r["normalized_skill"] for r in detail["requirements"]}
        assert any(skill and "python" in skill for skill in skills)

    download = await client.get(f"{JOBS}/{ids[0]}/file")
    assert download.content == fixture_bytes("job_backend.pdf")
    assert download.headers["content-disposition"].startswith("attachment;")

    for job_id in ids:
        assert (await client.delete(f"{JOBS}/{job_id}", headers=s.headers())).status_code == 204
    assert stored_files(settings) == []
    assert await pending_deletions(session) == []


async def test_requirements_review_edit_add_remove(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    job = (await _paste(client, s.headers())).json()

    early = await client.put(
        f"{JOBS}/{job['id']}/requirements", json={"requirements": []}, headers=s.headers()
    )
    assert early.status_code == 409
    assert early.json()["error"]["code"] == "DOCUMENT_NOT_READY"

    await run_document_jobs(settings, sessionmaker)
    detail = (await client.get(f"{JOBS}/{job['id']}")).json()
    original = detail["requirements"]
    assert len(original) >= 3
    kept, edited, removed = original[0], original[1], original[2]
    revision = detail["requirements_revision"]

    response = await client.put(
        f"{JOBS}/{job['id']}/requirements",
        json={
            "requirements": [
                {"id": kept["id"], "category": kept["category"], "text": kept["text"]},
                {
                    "id": edited["id"],
                    "category": "required_skill",
                    "text": "Go",
                    "min_years": 2,
                },
                {"category": "tool", "text": "  Terraform  "},
            ]
        },
        headers=s.headers(),
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["requirements_revision"] == revision + 1
    by_text = {r["text"]: r for r in updated["requirements"]}
    assert by_text[kept["text"]]["source"] == "extracted"
    assert by_text[kept["text"]]["evidence"] == kept["evidence"]
    assert by_text["Go"]["source"] == "user_edited"
    assert by_text["Go"]["min_years"] == 2
    assert by_text["Go"]["normalized_skill"] == "go"
    assert by_text["Terraform"]["source"] == "user_added"
    assert by_text["Terraform"]["evidence"] is None
    assert [r["text"] for r in updated["requirements"]] == [kept["text"], "Go", "Terraform"]
    assert removed["text"] not in by_text
    # Removed rows are kept for history, flagged as deleted by the user.
    row = await session.get(JobRequirement, removed["id"])
    assert row is not None and row.is_deleted_by_user

    unknown = await client.put(
        f"{JOBS}/{job['id']}/requirements",
        json={"requirements": [{"id": removed["id"], "category": "tool", "text": "x"}]},
        headers=s.headers(),
    )
    assert unknown.status_code == 400
    invalid = await client.put(
        f"{JOBS}/{job['id']}/requirements",
        json={"requirements": [{"category": "tool", "text": "bad\u0000text"}]},
        headers=s.headers(),
    )
    assert invalid.status_code == 422


async def test_update_list_search_and_validation(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    _, s = await verified_user(client, session)
    first = (await _paste(client, s.headers(), title="Data Engineer", company_name="Lumen")).json()
    await _paste(client, s.headers(), title="Backend Engineer", company_name="Contoso")

    patched = await client.patch(
        f"{JOBS}/{first['id']}",
        json={"location": "Remote", "experience_level": "mid"},
        headers=s.headers(),
    )
    assert patched.status_code == 200, patched.text
    assert (patched.json()["location"], patched.json()["experience_level"]) == ("Remote", "mid")

    assert (await client.get(JOBS)).json()["total"] == 2
    found = (await client.get(JOBS, params={"q": "lumen"})).json()
    assert [j["id"] for j in found["items"]] == [first["id"]]
    assert (await client.get(JOBS, params={"q": "%"})).json()["total"] == 0

    too_short = await client.post(JOBS, json={"text": "Python dev"}, headers=s.headers())
    assert too_short.status_code == 422
    too_long = await client.post(
        JOBS, json={"text": "x" * (settings.job_paste_max_chars + 1)}, headers=s.headers()
    )
    assert too_long.status_code == 400
    assert too_long.json()["error"]["code"] == "DOCUMENT_TOO_LONG"
    extra = await client.post(JOBS, json={"text": job_text(), "owner": "x"}, headers=s.headers())
    assert extra.status_code == 422
    bad_file = await client.post(
        f"{JOBS}/upload",
        files={"file": ("job.txt", b"plain text job", "text/plain")},
        headers=s.headers(),
    )
    assert bad_file.status_code == 415
    paste_download = await client.get(f"{JOBS}/{first['id']}/file")
    assert paste_download.status_code == 404


async def test_job_descriptions_are_private(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    _, owner = await verified_user(client, session)
    job = (
        await client.post(
            f"{JOBS}/upload",
            files={"file": ("jd.pdf", fixture_bytes("job_backend.pdf"), PDF_MIME)},
            headers=owner.headers(),
        )
    ).json()
    _, intruder = await verified_user(client, session)
    for method, url, kwargs in [
        ("GET", f"{JOBS}/{job['id']}", {}),
        ("GET", f"{JOBS}/{job['id']}/file", {}),
        ("PATCH", f"{JOBS}/{job['id']}", {"json": {"title": "x"}}),
        ("PUT", f"{JOBS}/{job['id']}/requirements", {"json": {"requirements": []}}),
        ("POST", f"{JOBS}/{job['id']}/retry", {}),
        ("DELETE", f"{JOBS}/{job['id']}", {}),
    ]:
        response = await client.request(method, url, headers=intruder.headers(), **kwargs)
        assert response.status_code == 404, (method, url, response.text)
    assert (await client.get(JOBS)).json()["total"] == 0
    assert len(stored_files(settings)) == 1
    rows = (await session.execute(select(JobRequirement))).scalars().all()
    assert rows == []
