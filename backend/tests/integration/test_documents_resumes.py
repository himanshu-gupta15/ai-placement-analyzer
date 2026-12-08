"""Resume upload → background processing → read/download/version/delete over real HTTP."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models import Resume, ResumeSection, ResumeVersion
from tests.document_fixtures import DOCX_MIME, PDF_MIME, fixture_bytes
from tests.integration.auth_helpers import register_and_login, use
from tests.integration.document_helpers import (
    RESUMES,
    pending_deletions,
    run_document_jobs,
    stored_files,
    upload_resume,
    verified_user,
)


def _version_url(resume_id: str, version_id: str) -> str:
    return f"{RESUMES}/{resume_id}/versions/{version_id}"


async def _processed(
    client: httpx.AsyncClient,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    accepted: httpx.Response,
) -> dict:
    assert accepted.status_code == 202, accepted.text
    await run_document_jobs(settings, sessionmaker)
    body = accepted.json()
    detail = await client.get(_version_url(body["resume_id"], body["version"]["id"]))
    assert detail.status_code == 200
    return detail.json()


# --- the happy path -------------------------------------------------------------


async def test_pdf_resume_is_uploaded_processed_downloaded_and_deleted(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    user_id, s = await verified_user(client, session)
    accepted = await upload_resume(client, s, "resume_standard.pdf", title="Backend resume")
    assert accepted.status_code == 202, accepted.text
    body = accepted.json()
    version = body["version"]
    assert version["version_number"] == 1
    assert version["original_filename"] == "resume_standard.pdf"
    assert version["mime_type"] == PDF_MIME
    assert version["page_count"] == 1
    assert version["processing"]["status"] in {"uploaded", "pending"}
    assert "storage_key" not in accepted.text and settings.storage_local_root not in accepted.text

    # The file is stored under a generated key, outside anything user-controlled.
    files = stored_files(settings)
    assert len(files) == 1
    assert files[0].startswith(f"users/{user_id}/resumes/")
    assert "resume_standard" not in files[0]

    await run_document_jobs(settings, sessionmaker)
    detail = (await client.get(_version_url(body["resume_id"], version["id"]))).json()
    assert detail["processing"]["status"] == "completed"
    assert detail["processing"]["error_code"] is None
    assert detail["processing"]["attempt_count"] == 1
    assert [s["section_type"] for s in detail["sections"]] == [
        "contact",
        "summary",
        "education",
        "experience",
        "projects",
        "skills",
        "certifications",
        "achievements",
    ]
    parsed = detail["parsed"]
    assert parsed["schema_version"] == "resume.v1"
    assert parsed["personal_info"]["email"] == "priya.raman@example.com"
    skills = {s["name"] for s in parsed["technical_skills"]}
    assert {"Python", "FastAPI", "Docker"} <= skills
    for skill in parsed["technical_skills"]:
        assert skill["evidence"]["page"] == 1
        assert skill["evidence"]["char_end"] > skill["evidence"]["char_start"]
    experience = next(s for s in detail["sections"] if s["section_type"] == "experience")
    assert any(item["kind"] == "experience" for item in experience["items"])
    assert detail["pages"][0]["number"] == 1
    assert detail["extraction"]["ai_provider"] == "fake"
    assert detail["extraction"]["verification"]["dropped_total"] == 0
    assert detail["normalized_text"] is None
    with_text = await client.get(
        _version_url(body["resume_id"], version["id"]), params={"include_text": "true"}
    )
    assert with_text.json()["normalized_text"].startswith("Priya Raman")

    listing = (await client.get(RESUMES)).json()
    assert listing["total"] == 1
    assert listing["items"][0]["title"] == "Backend resume"
    assert listing["items"][0]["current_version"]["processing"]["status"] == "completed"

    download = await client.get(_version_url(body["resume_id"], version["id"]) + "/file")
    assert download.status_code == 200
    assert download.content == fixture_bytes("resume_standard.pdf")
    assert download.headers["content-type"] == PDF_MIME
    assert download.headers["content-disposition"].startswith("attachment;")
    assert download.headers["cache-control"] == "private, no-store"
    assert download.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in download.headers["content-security-policy"]

    deleted = await client.delete(f"{RESUMES}/{body['resume_id']}", headers=s.headers())
    assert deleted.status_code == 204
    assert stored_files(settings) == []
    assert await pending_deletions(session) == []
    assert (await client.get(f"{RESUMES}/{body['resume_id']}")).status_code == 404
    count = await session.scalar(select(func.count()).select_from(ResumeSection))
    assert count == 0


async def test_docx_resume_is_processed(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    detail = await _processed(
        client, settings, sessionmaker, await upload_resume(client, s, "resume_template.docx")
    )
    assert detail["mime_type"] == DOCX_MIME
    assert detail["page_count"] is None
    assert detail["processing"]["status"] == "completed"
    assert detail["parsed"]["personal_info"]["email"] == "arjun.mehta@example.com"
    assert {"Airflow", "Snowflake"} <= {s["name"] for s in detail["parsed"]["technical_skills"]}
    assert all(s["evidence"]["page"] is None for s in detail["parsed"]["technical_skills"])


async def test_unusual_docx_and_two_column_pdf_are_processed(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    unusual = await _processed(
        client, settings, sessionmaker, await upload_resume(client, s, "resume_unusual.docx")
    )
    assert [x["section_type"] for x in unusual["sections"]] == ["contact", "experience", "skills"]
    columns = await _processed(
        client, settings, sessionmaker, await upload_resume(client, s, "resume_two_column.pdf")
    )
    assert columns["processing"]["status"] == "completed"
    assert "Kubernetes" in {x["name"] for x in columns["parsed"]["technical_skills"]}


async def test_multipage_resume_keeps_page_references(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    detail = await _processed(
        client, settings, sessionmaker, await upload_resume(client, s, "resume_multipage.pdf")
    )
    assert detail["page_count"] == 3
    assert [p["is_empty"] for p in detail["pages"]] == [False, True, False]
    assert detail["extraction"]["empty_pages"] == [2]
    certifications = detail["parsed"]["certifications"]
    assert certifications and certifications[0]["evidence"]["page"] == 3
    experience = detail["parsed"]["experience"]
    assert experience and experience[0]["evidence"]["page"] == 1


# --- failures surfaced to the user ------------------------------------------------


async def test_scanned_pdf_fails_with_ocr_required_and_is_not_retryable(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    accepted = await upload_resume(client, s, "resume_scanned.pdf")
    detail = await _processed(client, settings, sessionmaker, accepted)
    processing = detail["processing"]
    assert processing["status"] == "failed"
    assert processing["error_code"] == "OCR_REQUIRED"
    assert "scanned" in processing["error_message"].lower()
    assert processing["retryable"] is False
    body = accepted.json()
    retry = await client.post(
        _version_url(body["resume_id"], body["version"]["id"]) + "/retry", headers=s.headers()
    )
    assert retry.status_code == 409
    assert retry.json()["error"]["code"] == "DOCUMENT_NOT_RETRYABLE"
    # The original file is kept so the user can still download what they uploaded.
    assert len(stored_files(settings)) == 1


async def test_damaged_pdf_that_opens_fails_during_processing(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """A truncated PDF opens (MuPDF repairs it) but has no usable content."""
    _, s = await verified_user(client, session)
    detail = await _processed(
        client, settings, sessionmaker, await upload_resume(client, s, "resume_corrupted.pdf")
    )
    assert detail["processing"]["status"] == "failed"
    assert detail["processing"]["error_code"] == "DOCUMENT_CORRUPTED"
    assert detail["processing"]["retryable"] is False


@pytest.mark.parametrize(
    ("fixture", "data", "filename", "content_type", "status", "code"),
    [
        ("resume_encrypted.pdf", None, None, None, 422, "DOCUMENT_ENCRYPTED"),
        (
            "resume_standard.pdf",
            b"%PDF-1.4\n" + b"\x00\xff" * 500,
            None,
            None,
            422,
            "DOCUMENT_CORRUPTED",
        ),
        (
            "resume_template.docx",
            b"PK\x03\x04" + b"\x00" * 200,
            None,
            None,
            415,
            "UNSUPPORTED_FILE_TYPE",
        ),
        ("resume_standard.pdf", b"", None, None, 422, "EMPTY_FILE"),
        ("resume_standard.pdf", None, "resume.txt", "text/plain", 415, "UNSUPPORTED_FILE_TYPE"),
        ("resume_standard.pdf", None, "resume.exe", None, 415, "UNSUPPORTED_FILE_TYPE"),
        ("resume_standard.pdf", None, "resume.docx", None, 422, "FILE_TYPE_MISMATCH"),
        ("resume_standard.pdf", None, None, "image/png", 422, "FILE_TYPE_MISMATCH"),
        ("resume_template.docx", None, "resume.pdf", PDF_MIME, 422, "FILE_TYPE_MISMATCH"),
        ("resume_standard.pdf", b"MZ\x90\x00 not a pdf", None, None, 415, "UNSUPPORTED_FILE_TYPE"),
    ],
)
async def test_rejected_uploads_store_nothing(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    fixture: str,
    data: bytes | None,
    filename: str | None,
    content_type: str | None,
    status: int,
    code: str,
) -> None:
    _, s = await verified_user(client, session)
    response = await upload_resume(
        client, s, fixture, data=data, filename=filename, content_type=content_type
    )
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    assert stored_files(settings) == []
    assert await pending_deletions(session) == []
    assert await session.scalar(select(func.count()).select_from(ResumeVersion)) == 0
    assert await session.scalar(select(func.count()).select_from(Resume)) == 0


async def test_oversized_upload_is_refused(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    _, s = await verified_user(client, session)
    big = fixture_bytes("resume_standard.pdf") + b"\n%" + b"x" * settings.upload_max_bytes
    response = await upload_resume(client, s, data=big)
    assert response.status_code == 413
    assert response.json()["error"]["code"] in {"FILE_TOO_LARGE", "PAYLOAD_TOO_LARGE"}
    assert stored_files(settings) == []


async def test_missing_file_field_is_a_validation_error(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    _, s = await verified_user(client, session)
    response = await client.post(RESUMES, data={"title": "x"}, headers=s.headers())
    assert response.status_code == 422


# --- names, duplicates and versions -----------------------------------------------


@pytest.mark.parametrize(
    ("filename", "stored"),
    [
        ("../../../../etc/passwd.pdf", "passwd.pdf"),
        ("..\\..\\boot.ini\\cv.pdf", "cv.pdf"),
        ('cv"; filename="evil.html.pdf', None),  # quotes never reach the header unescaped
        ("résumé‮.pdf", "résumé.pdf"),
    ],
)
async def test_malicious_filenames_are_neutralised(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    filename: str,
    stored: str | None,
) -> None:
    user_id, s = await verified_user(client, session)
    response = await upload_resume(client, s, filename=filename, content_type=PDF_MIME)
    assert response.status_code == 202, response.text
    version = response.json()["version"]
    if stored is not None:
        assert version["original_filename"] == stored
    [key] = stored_files(settings)
    assert key.startswith(f"users/{user_id}/resumes/") and ".." not in key
    download = await client.get(_version_url(response.json()["resume_id"], version["id"]) + "/file")
    disposition = download.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="')
    fallback = disposition.removeprefix('attachment; filename="').split('"; filename*=')[0]
    assert '"' not in fallback and "\\" not in fallback
    assert "\r" not in disposition and "\n" not in disposition


async def test_duplicate_upload_is_rejected_per_user(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    _, s = await verified_user(client, session)
    first = await upload_resume(client, s)
    duplicate = await upload_resume(client, s, title="Another title")
    assert duplicate.status_code == 409
    error = duplicate.json()["error"]
    assert error["code"] == "DUPLICATE_DOCUMENT"
    assert error["details"]["resume_id"] == first.json()["resume_id"]
    assert len(stored_files(settings)) == 1  # the duplicate's bytes were never stored

    # A different user may upload the same file.
    _, other = await verified_user(client, session)
    assert (await upload_resume(client, other)).status_code == 202


async def test_titles_default_from_filename_and_stay_unique(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    _, s = await verified_user(client, session)
    first = await upload_resume(client, s, "resume_standard.pdf")
    second = await upload_resume(client, s, "resume_two_column.pdf", filename="resume_standard.pdf")
    titles = {
        (await client.get(f"{RESUMES}/{r.json()['resume_id']}")).json()["title"]
        for r in (first, second)
    }
    assert titles == {"resume_standard", "resume_standard (2)"}
    conflict = await upload_resume(client, s, "resume_template.docx", title="resume_standard")
    assert conflict.status_code == 409


async def test_versions_rename_and_version_deletion(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    _, s = await verified_user(client, session)
    first = (await upload_resume(client, s, "resume_standard.pdf")).json()
    resume_id = first["resume_id"]
    second = await upload_resume(client, s, "resume_multipage.pdf", resume_id=resume_id)
    assert second.status_code == 202
    assert second.json()["version"]["version_number"] == 2
    await run_document_jobs(settings, sessionmaker)

    detail = (await client.get(f"{RESUMES}/{resume_id}")).json()
    assert detail["current_version_id"] == second.json()["version"]["id"]
    assert [v["version_number"] for v in detail["versions"]] == [2, 1]
    assert all(v["processing"]["status"] == "completed" for v in detail["versions"])
    assert len(stored_files(settings)) == 2

    renamed = await client.patch(
        f"{RESUMES}/{resume_id}", json={"title": "  Final   resume "}, headers=s.headers()
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["title"] == "Final resume"

    removed = await client.delete(
        _version_url(resume_id, second.json()["version"]["id"]), headers=s.headers()
    )
    assert removed.status_code == 204
    detail = (await client.get(f"{RESUMES}/{resume_id}")).json()
    assert detail["current_version_id"] == first["version"]["id"]
    assert len(stored_files(settings)) == 1

    last = await client.delete(_version_url(resume_id, first["version"]["id"]), headers=s.headers())
    assert last.status_code == 409


# --- access control --------------------------------------------------------------


async def test_other_users_cannot_see_download_change_or_delete(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings
) -> None:
    _, owner = await verified_user(client, session)
    body = (await upload_resume(client, owner)).json()
    resume_id, version_id = body["resume_id"], body["version"]["id"]

    _, intruder = await verified_user(client, session)
    for method, url, kwargs in [
        ("GET", f"{RESUMES}/{resume_id}", {}),
        ("GET", _version_url(resume_id, version_id), {}),
        ("GET", _version_url(resume_id, version_id) + "/file", {}),
        ("PATCH", f"{RESUMES}/{resume_id}", {"json": {"title": "mine"}}),
        ("POST", _version_url(resume_id, version_id) + "/retry", {}),
        ("DELETE", _version_url(resume_id, version_id), {}),
        ("DELETE", f"{RESUMES}/{resume_id}", {}),
    ]:
        response = await client.request(method, url, headers=intruder.headers(), **kwargs)
        assert response.status_code == 404, (method, url)
    # Mixing the owner's resume id with the intruder's own version is not a way in either.
    other = (await upload_resume(client, intruder, "resume_template.docx")).json()
    crossed = await client.get(_version_url(resume_id, other["version"]["id"]) + "/file")
    assert crossed.status_code == 404
    new_version = await upload_resume(client, intruder, "resume_unusual.docx", resume_id=resume_id)
    assert new_version.status_code == 404
    assert (await client.get(RESUMES)).json()["total"] == 1  # only their own

    use(client, owner)
    assert (await client.get(f"{RESUMES}/{resume_id}")).status_code == 200
    assert len(stored_files(settings)) == 2


async def test_unverified_unauthenticated_and_csrf_less_requests_are_refused(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    _, s = await register_and_login(client)
    use(client, s)
    unverified = await upload_resume(client, s)
    assert unverified.status_code == 403
    assert unverified.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
    assert (await client.get(RESUMES)).status_code == 403

    await verified_user(client, session)
    no_csrf = await client.post(
        RESUMES, files={"file": ("cv.pdf", fixture_bytes("resume_standard.pdf"), PDF_MIME)}
    )
    assert no_csrf.status_code == 403

    client.cookies.clear()
    assert (await client.get(RESUMES)).status_code == 401
    random_id = uuid.uuid4()
    assert (await client.get(f"{RESUMES}/{random_id}/versions/{random_id}/file")).status_code == 401
