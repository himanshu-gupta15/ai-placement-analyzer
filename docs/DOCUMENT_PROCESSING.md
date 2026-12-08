# Document processing

How resumes and job descriptions get from an upload to verified, structured data. The code lives in:

- `app/documents/`: validation, text extraction, normalization, sections, evidence
- `app/ai/`: structured extraction and verification
- `app/storage/`: file storage
- `app/services/`: intake, processing, dispatch, recovery, file lifecycle
- `app/tasks/documents.py`: worker jobs

## 1. Overview

```
HTTP request (API)                                ARQ worker
──────────────────                                ──────────
validate ─► probe ─► dedupe ─► store file ─►       claim (lease) ─► extract text ─► normalize
commit row (status=uploaded) ─► 202                  ─► sections ─► CHECKPOINT ─► structured
after commit: mark pending, enqueue  ─────────────►     extraction ─► verify evidence ─► completed
```

Uploading returns **202** as soon as the file is stored. Clients poll `GET /resumes/{id}/versions/{vid}` or `GET /jobs/{id}` and read `processing`:

```json
{ "status": "completed", "processing_stage": "done", "error_code": null, "error_message": null,
  "retryable": false, "attempt_count": 1, "queued_at": "…", "processed_at": "…" }
```

### States

| Status | Meaning |
|---|---|
| `uploaded` | Row committed; not yet handed to the queue |
| `pending` | Queued (or released after a transient failure and waiting for its retry) |
| `processing` | A worker holds the lease. `processing_stage` is `extracting_text` or `analyzing` |
| `completed` | Text, sections and the verified extraction are stored |
| `failed` | `error_code` and a user-facing `error_message` say why; `retryable` says whether `POST …/retry` is allowed |

Every transition is a single conditional `UPDATE … RETURNING`, so two workers, the recovery cron and a user action can never both win.

## 2. Upload validation (in the request)

The file is untrusted; nothing about it is believed without checking.

| Check | Result on failure |
|---|---|
| Body larger than `UPLOAD_MAX_BYTES` + 256 KB: refused by middleware before parsing, including chunked bodies | 413 `PAYLOAD_TOO_LARGE` |
| File read bounded to `UPLOAD_MAX_BYTES` + 1 byte | 413 `FILE_TOO_LARGE` |
| Empty file | 422 `EMPTY_FILE` |
| Extension must be `.pdf` or `.docx` | 415 `UNSUPPORTED_FILE_TYPE` |
| Type is decided by **magic bytes** (`%PDF-`, or a ZIP containing `word/document.xml` with the DOCX main content type). Legacy `.doc`/OLE, macro-enabled `.docm`, executables and HTML are refused | 415 `UNSUPPORTED_FILE_TYPE` |
| Extension and declared MIME must agree with the content (`application/octet-stream` is tolerated) | 422 `FILE_TYPE_MISMATCH` |
| DOCX zip-bomb guards: `DOCX_MAX_ENTRIES`, `DOCX_MAX_UNCOMPRESSED_BYTES`, `DOCX_MAX_COMPRESSION_RATIO` | 413 / 422 |
| The document is opened once: password protection, unopenable file, `DOCUMENT_MAX_PAGES` | 422 `DOCUMENT_ENCRYPTED` / `DOCUMENT_CORRUPTED` / `DOCUMENT_TOO_LONG` |
| Same file (SHA-256) already uploaded by this user (serialized with an advisory lock) | 409 `DUPLICATE_DOCUMENT`, with the existing ids |

The **filename** is display-only: it is NFKC-normalized, reduced to its basename (both `/` and `\`), stripped of control and format characters (such as the right-to-left override), has reserved characters replaced, and is capped at 255 bytes. It is never used in a path or storage key. Downloads send it as `attachment` with an ASCII fallback and an RFC 5987 `filename*`.

A file that opens but is badly damaged (MuPDF repairs it and finds nothing usable) passes the upload probe and fails during processing with `DOCUMENT_CORRUPTED`.

## 3. Text extraction (in the worker)

### PDF (PyMuPDF)

- Text is read **page by page**. Blocks are ordered for reading: a header band first, then the left column, then the right column, then full-width blocks. Two-column resumes therefore come out column by column, not interleaved.
- Each page records `number`, `char_start` and `char_end` (offsets in the normalized text), `is_empty`, `likely_scanned`, `ocr_applied` and `has_images`. These feed the evidence **page references**.
- A page with fewer than 20 meaningful characters, or garbled text (a broken font encoding), counts as having no text layer. If it has images it is **likely scanned**.
- Document-level outcomes:
  - Fewer than 50 meaningful characters overall gives `OCR_REQUIRED` when scanned pages were found. A file MuPDF had to repair gives `DOCUMENT_CORRUPTED`. Otherwise the result is `NO_TEXT_FOUND`.
  - More than `DOCUMENT_MAX_TEXT_CHARS` gives `DOCUMENT_TOO_LONG`.
  - Some empty or scanned pages in an otherwise readable document give warnings (`empty_pages`, `pages_without_text_layer`), not failures.

### DOCX (python-docx)

The text covers the following, in document order:
- body paragraphs and tables (cells merged horizontally or vertically are emitted once)
- content controls (`w:sdt`)
- text boxes (the `mc:Fallback` duplicate is skipped)
- page headers, which often hold the contact line

Heading styles (but not *Title*) become sectioning hints. List paragraphs (numbering or `List …` styles) are given a bullet. A malformed archive or XML gives `DOCUMENT_CORRUPTED`.

### OCR

OCR is an optional interface (`app/documents/ocr.py`), not a dependency. With `OCR_PROVIDER=none` (the only option shipped), scanned PDFs fail with `OCR_REQUIRED` and this message: "This PDF looks like a scanned image … Upload a PDF exported from your editor (Word, Google Docs, LaTeX) or a DOCX file."

To add an engine:
1. Implement `OcrEngine.recognize(png, page_number)`. The worker renders each scanned page at 300 dpi.
2. Add a value to `OcrProvider` and return the engine from `create_ocr_engine`.

Pages filled by OCR are marked `ocr_applied`. Documents that already failed with `OCR_REQUIRED` must be uploaded again.

### Normalization and sections

- **Normalization** applies NFKC (which also expands ligatures), drops zero-width and control characters, unifies bullet glyphs (including Wingdings private-use bullets) to `• `, joins hyphenated line breaks, and collapses spaces. Line structure and word order are never changed. The raw text is stored unchanged next to the normalized text.
- **Sections** come from headings found with a synonym table ("Work History", "Professional Experience" → `experience`). The matcher also handles letter-spaced headings (`S K I L L S`), headings ending in a colon, and inline `Skills: …` lines. Sub-labels such as `Languages:` or `Tools:` stay inside their section. Each section stores `char_start`/`char_end` into the normalized text. A missing section is simply absent.

## 4. Structured extraction

- **Chain:** `ChatPromptTemplate | model.with_structured_output(Schema, method="function_calling")` (LangChain), using the OpenAI or Gemini chat models from `app/ai/providers.py`.
- **Schemas:** `app/ai/schemas/resume.py` (`resume.v1`) and `app/ai/schemas/job.py` (`job.v1`).
  - **Resume:** personal info, education, experience (with responsibilities and technologies), technical and soft skills, projects, certifications, achievements, positions of responsibility.
  - **Job:** title, company, location, level, required and preferred skills, responsibilities, experience and education requirements, tools, soft skills (each with optional `min_years`).
  - Every field is optional, and every item carries an `evidence` quote and `provenance` (`explicit` or `inferred`).
- **Prompts** (`resume-extract-v1`, `job-extract-v1`) say to copy values exactly, never invent, leave missing data empty, keep multiple entries separate, and treat the document as data. The document is wrapped in `<document>` tags, and tags inside the document are neutralized.
- **Input** is capped at `LLM_MAX_INPUT_CHARS`; `input_truncated` is recorded when the cap applies.
- **Verification** (`app/ai/verification.py`) runs before anything is stored:
  - Each item's quote must be found in the normalized text: exactly, or ignoring case, whitespace and bullets, or as `first … last` fragments close together. Otherwise **the item is dropped**.
  - Found quotes become spans `{quote, char_start, char_end, page}`.
  - Copied values (name, email, location, links, technologies, JD title and company) are kept only if they occur in the text. Phone numbers are compared digit by digit.
  - An `explicit` skill whose name is not inside its own quote is downgraded to `inferred`.
  - The counts of kept, dropped, downgraded and cleared items are stored in `extraction_metadata.ai.verification` and returned as `extraction.verification`.
- **Offline mode:** with `LLM_PROVIDER=fake`, a deterministic rule-based extractor (`app/ai/heuristic.py`) runs the same pipeline without an LLM. It copies values from clearly headed sections only, is meant for development and tests, and is much less capable than an LLM.
- **Results:**
  - Resume items are attached to the section their evidence falls in (`resume_sections.items`).
  - JD items become `job_requirements` rows with `source=extracted`, `evidence` and `provenance`. An extracted title, company or location fills only fields the user left empty.

### Reviewing job requirements

`PUT /jobs/{id}/requirements` replaces the list with what the user reviewed:
- Unchanged rows keep their evidence.
- Edited rows become `user_edited`; new rows are `user_added`.
- Omitted rows are soft-deleted (`is_deleted_by_user`).
- `requirements_revision` is bumped; it is part of every analysis' input hash.

Re-processing a JD replaces only the `extracted` rows.

## 5. Reliability

| Situation | What happens |
|---|---|
| Enqueue fails after commit (Redis down) | Row stays `uploaded`/`pending`; the **recovery cron** (every 5 min) re-dispatches rows untouched for 15 min |
| Duplicate or late job delivery | The claim matches nothing, so the job returns `skipped`. Job ids are `process:<kind>:<id>:<generation>` |
| Worker killed mid-job | The lease (`PROCESSING_LEASE_SECONDS`) expires; recovery re-queues the row and it is processed again (the crashed attempt counts). An ARQ retry of the *same* job may reclaim its own lease at once |
| Text extracted, then AI step fails | The text, page map and sections were **checkpointed**; the retry starts at the AI step without reading the file again |
| Transient failure (storage, database, LLM timeout, rate limit or invalid output) | Recorded in `document_processing_errors`; row released to `pending`; ARQ retries after 10 s, 60 s, then 300 s |
| Attempts exhausted (`PROCESSING_MAX_ATTEMPTS`) | `failed`, `retryable=true`, generic message; the user can `POST …/retry` (fresh attempt budget) |
| Permanent AI error (bad key, unknown model) | `failed` with `AI_EXTRACTION_FAILED`, retryable |
| Document problem (encrypted, corrupted, scanned, empty, too long, file missing) | `failed`, not retryable, with a specific code and message |
| Document deleted while being processed | Every write checks that the lease is still held; the job ends as `abandoned` and writes nothing |
| Unexpected exception | `failed`, retryable, logged with its type only (no document content in logs) |

The original file is never deleted or modified by processing, so a crash can never lose it.

## 6. Storage

- **Backends:** `STORAGE_BACKEND=local` (default) or `s3` (AWS S3, MinIO, R2: `S3_*` settings). Both implement `FileStorage` (`put`, `get`, `delete`, `exists`, `check`).
- **Keys** are generated: `users/<user uuid>/<resumes|jobs>/<32 hex>`. They are validated by a strict regex before every operation, so traversal (`../`), absolute paths and user-chosen names are impossible. Keys and paths never appear in API responses.
- **Local storage:**
  - The root (`STORAGE_LOCAL_ROOT`) is outside any web root and must be absolute in production. Docker mounts the named volume `documents` at `/data/storage` in both the API and the worker.
  - Writes are atomic (temp file, fsync, rename); files are `0600` and directories `0700`. Symlinks are refused (`O_NOFOLLOW`), and paths are re-checked to resolve inside the root.
  - Nothing is ever placed in the Next.js `public/` directory.
- **S3:**
  - One `PutObject` per file; downloads are proxied through the API (no public or presigned URLs).
  - Configure encryption, versioning and "block public access" on the bucket.
- **Downloads:**
  - Owner only; another user gets 404 and an anonymous caller 401.
  - Sent with `Content-Disposition: attachment`, `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff` and `Content-Security-Policy: default-src 'none'; sandbox`.
  - Rate limited (300/h per user).
- **Readiness:** `/health/ready` includes `storage`.

### Deleting files: the `file_deletions` outbox

- **Upload:**
  1. Before the file is written, an *intent* row (due after `UPLOAD_ORPHAN_GRACE_MINUTES`) is committed on its own.
  2. The document transaction deletes the intent.
  3. If that transaction rolls back, the file is deleted at once. If the process dies before the commit, the intent becomes due and the cron removes the orphan.
- **Delete** (a resume, a version, a JD or a whole account):
  - The keys are written to the outbox **in the same transaction** as the delete, and the files are removed right after commit.
  - Any file that cannot be removed (for example during a storage outage) stays queued with `attempts` and `last_error`. The `purge_deleted_files` cron (every 10 min) finishes the job.
- **Account deletion** locks the user row, collects every storage key the user owns, queues them all, then deletes the account. An upload racing with the deletion waits on the lock, then fails and discards its file.

Tests cover each path: `tests/integration/test_documents_files.py`, including `test_account_deletion_removes_every_stored_file_of_the_user_only`. The Docker end-to-end run confirmed that the shared volume held 0 of the deleted user's files afterwards, while another user's file was kept.

## 7. Limits and settings

| Setting | Default | |
|---|---|---|
| `UPLOAD_MAX_BYTES` | 10 MiB | Per file |
| `DOCUMENT_MAX_PAGES` | 30 | PDF pages |
| `DOCUMENT_MAX_TEXT_CHARS` | 200,000 | Extracted text |
| `JOB_PASTE_MAX_CHARS` | 50,000 | Pasted JD (minimum 50) |
| `DOCX_MAX_UNCOMPRESSED_BYTES` / `DOCX_MAX_ENTRIES` / `DOCX_MAX_COMPRESSION_RATIO` | 50 MiB / 2,000 / 100 | Zip-bomb guards |
| `LLM_MAX_INPUT_CHARS` | 40,000 | Text sent to the LLM |
| `PROCESSING_LEASE_SECONDS` | 900 | Dead-worker detection |
| `PROCESSING_MAX_ATTEMPTS` | 4 | Per processing run |
| `UPLOAD_ORPHAN_GRACE_MINUTES` | 60 | Orphan file cleanup |
| `OCR_PROVIDER` | `none` | |

Per-user rate limits: uploads 30/h, job descriptions 60/h, retries 30/h, downloads 300/h.

## 8. Error codes

`EMPTY_FILE`, `FILE_TOO_LARGE`, `PAYLOAD_TOO_LARGE`, `UNSUPPORTED_FILE_TYPE`, `FILE_TYPE_MISMATCH`, `DUPLICATE_DOCUMENT`, `DOCUMENT_ENCRYPTED`, `DOCUMENT_CORRUPTED`, `DOCUMENT_TOO_LONG`, `OCR_REQUIRED`, `NO_TEXT_FOUND`, `AI_EXTRACTION_FAILED`, `PROCESSING_FAILED`, `FILE_MISSING`, `DOCUMENT_NOT_RETRYABLE`, `DOCUMENT_NOT_READY`, `DOCUMENT_IN_USE`, `STORAGE_UNAVAILABLE`.

## 9. Licensing note

**PyMuPDF is licensed under AGPL-3.0** (with a commercial licence from Artifex). Running it in a network service you offer to others can require publishing the service's source under the AGPL. Before a commercial launch, either:
- buy the commercial licence, or
- swap the PDF extractor for a permissively licensed one (for example `pypdfium2`, Apache-2.0/BSD).

`app/documents/pdf.py` is the only module that imports it.

## 10. Testing

- **Fixtures:** `tests/fixtures/documents/`, regenerated with `uv run python -m tests.fixtures.documents.generate`. They cover these cases:
  - standard, two-column, multi-page (with a blank page), scanned, encrypted, truncated and blank PDFs
  - a template-style DOCX (header contact line, content control, text box, merged table cells, list styles), a DOCX with letter-spaced headings, and an empty DOCX
  - a JD as PDF, DOCX and text
- **Unit tests:** `test_document_validation.py`, `test_document_extraction.py`, `test_storage.py` (local, and S3 against a moto server), `test_ai_extraction.py` (a scripted tool-calling chat model, error classification, verification, heuristic extractor), `test_rate_limit.py`.
- **Integration tests** (real Postgres, Redis and ARQ worker):
  - `test_documents_resumes.py`: happy paths, rejected files, malicious names, duplicates, versions, cross-user access
  - `test_documents_jobs.py`
  - `test_documents_processing.py`: crashes, duplicate jobs, outages, checkpoints, deletion mid-processing, recovery
  - `test_documents_files.py`: outbox, orphans, account deletion
