# RAG: chunking, embeddings, storage and retrieval

This covers how processed resumes and job descriptions become searchable, and how search results stay grounded in the user's own documents.

```
process_document ──completed──► index_document (ARQ)                       API (per request)
                                 │ claim (embedding_status pending→processing)   │
                                 │ chunk (section-aware)                         │ embed query
                                 │ hash → reuse existing vectors                 │ vector ┐
                                 │ embed the rest (batched, validated)           │ keyword├─ RRF ─ rerank ─ top-k
                                 └ replace chunks in one transaction             │ exact  ┘   (+ source refs)
                                          ▼                                      ▼
                                  document_chunks (pgvector, tsvector)  ◄── WHERE user_id = :uid AND …
```

Code: [`app/ai/rag/`](../backend/app/ai/rag) (chunking, retrieval, evaluation), [`app/ai/embeddings.py`](../backend/app/ai/embeddings.py), [`app/services/indexing.py`](../backend/app/services/indexing.py), [`app/repositories/chunks.py`](../backend/app/repositories/chunks.py), [`app/services/search.py`](../backend/app/services/search.py).

## 1. Indexing lifecycle

Indexing has its own state on `resume_versions` and `job_descriptions`, separate from processing:

| Column | Meaning |
|---|---|
| `embedding_status` | `null` (not processed yet), `pending`, `processing`, `completed`, `failed` |
| `embedding_model`, `embedding_dim` | what the current chunks were embedded with |
| `embedding_text_sha256` | the `normalized_text_sha256` that was indexed (detects stale chunks) |
| `embedding_attempts`, `embedding_error` | retry bookkeeping; the error is a short code, never provider text |
| `chunk_count`, `embedded_at` | result |

- When processing completes, the row is set to `pending` in the same transaction, and an `index_document` job is enqueued (best effort; the recovery cron re-enqueues anything lost).
- **An embedding outage never fails a document.** The document stays `completed` and usable; only search and evidence wait.
- **Claiming** is an atomic `UPDATE … WHERE embedding_status = 'pending' (or processing with an expired 15-minute lease)`, so duplicate or late jobs do nothing.
- **Writing** happens in one transaction, and only if the claim is still held *and* the text hash is unchanged. It deletes the document's previous chunks and inserts the new set, so readers never see a half-indexed document.
- **Failures:**
  - transient (timeouts, 429, 5xx, connection errors): released to `pending` and retried with backoff, up to `PROCESSING_MAX_ATTEMPTS`;
  - permanent (400/401/403, a wrong vector size): `failed` at once with `embedding_permanent` or `embedding_invalid_output`;
  - the recovery cron (every 5 minutes) re-enqueues stalled rows and fails those that exhausted their attempts.
- **Re-index:** `POST /resumes/{id}/versions/{vid}/reindex` and `POST /jobs/{id}/reindex` (202). The response is `409 DOCUMENT_NOT_READY` while the document is still processing or being indexed. Use `python -m app.cli reembed` after a model change (see [EMBEDDINGS.md](EMBEDDINGS.md)).
- **Vector reuse:** each chunk stores `content_hash` (SHA-256 of the exact embedded text). Before calling the provider, the indexer looks up vectors this user already has for the same hash, model and dimension, and embeds only the rest. Re-indexing unchanged text costs no API calls; `extraction_metadata.indexing` records `vectors_reused` and `vectors_embedded`.

## 2. Chunking

`CHUNKING_STRATEGY=section` (default):

- Resumes use the sections found during processing; job descriptions use headings ("Responsibilities", "Requirements", "Nice to have", …), plus a heuristic that treats a short line followed by bullets as a heading. Text before the first heading is "Overview".
- **Chunks never cross a section boundary.** Text outside every section (the resume's contact header) is not indexed.
- In Experience, Projects and Education, lines are grouped into **entries** (a header line plus its bullets). Whole entries or lines are packed up to `CHUNK_SIZE` characters.
- An entry or line longer than `CHUNK_SIZE` is split by LangChain's `RecursiveCharacterTextSplitter` (`CHUNK_OVERLAP` overlap). A later piece of a split entry keeps the entry header ("Backend Intern | Brightpath | 2024") as **context**, so "- Wrote PostgreSQL migrations" is still embedded together with its job. Context is stored in `metadata.context` and is never part of `content`.
- What is embedded is `"<section name>: [<context>\n]<content>"`. What is stored and returned is `content` exactly as it appears in the document: `normalized_text[char_start:char_end] == content` always holds, and is tested.
- Chunks with the same text (case- and whitespace-insensitive) within one document are stored once (`duplicates_skipped` in the stats).

`CHUNKING_STRATEGY=recursive` ignores sections and splits the whole text by size.

**Chunk metadata:**
- columns: `user_id`, `document_type`, `resume_version_id` or `job_description_id`, `section_type`, `section_name`, `chunk_index`, `char_start`, `char_end`, `page_start`, `page_end`, `content_hash`, `embedding_model`, `embedding_dim`;
- JSON `metadata`:
  - resumes: `resume_id`, `version_number`;
  - JDs: `job_title`, `requirements_revision`;
  - both: `embedding_provider`, `chunking_strategy`, and `context` when the chunk has one.

## 3. Embedding providers

Every provider is a LangChain `Embeddings` wrapped in `ValidatedEmbeddings`, which implements the `EmbeddingProvider` interface: `embed_documents`, `embed_query`, `get_model_name`, `get_dimensions` and `provider_name`.

| `EMBEDDING_PROVIDER` | LangChain class | Notes |
|---|---|---|
| `openai` | `OpenAIEmbeddings(dimensions=EMBEDDING_DIM)` | `OPENAI_API_KEY` |
| `gemini` | `GoogleGenerativeAIEmbeddings(output_dimensionality=EMBEDDING_DIM)` | `GOOGLE_API_KEY` |
| `huggingface` | `HuggingFaceEndpointEmbeddings` (Inference API or endpoint) | `HUGGINGFACE_API_KEY`; the dimension is fixed by the model (e.g. MiniLM-L6 → 384) |
| `fake` | `HashingEmbeddings` (offline feature hashing of words, word pairs, char 4-grams) | deterministic, no network; **rejected when `ENV=production`** |

The wrapper adds:
- batching (`EMBEDDING_BATCH_SIZE`);
- a per-call timeout (`EMBEDDING_TIMEOUT_S`);
- retries with exponential backoff for transient errors (`EMBEDDING_MAX_RETRIES`; LangChain's own retries are off so they don't multiply);
- input cleaning: empty input is rejected, input is capped at 8,000 characters;
- validation of every vector: exact dimension, finite values, non-zero, right count.

Nothing assumes 1536 dimensions: the dimension always comes from `EMBEDDING_DIM`, which is checked against the model at startup.

The `fake` provider produces real vectors: hashed lexical features, stored in the real HNSW index and searched with real cosine distance. It is not semantic, though: it finds shared words and word pieces, not synonyms. Use a real provider to judge semantic quality.

## 4. Retrieval

`Retriever.retrieve(session, user_id, query, scope, top_k)` runs this pipeline:

1. **Embed the query** with the configured provider.
2. **Search three ways**, each a SQL query that starts with `user_id = :uid`, followed by the optional scope (document type, version IDs, JD IDs, section types):
   - **vector:** `embedding::vector(D) <=> :q` on the partial HNSW index, filtered by `embedding_dim = D AND embedding_model = :model`, so vectors of different models are never compared. Hits below `RETRIEVAL_MIN_SIMILARITY` are dropped.
   - **keyword:** PostgreSQL full-text search on the generated, GIN-indexed `content_tsv` column (English stemming over section name and content). Query words are ORed and ranked with `ts_rank_cd`.
   - **exact term:** whole-term matching for skill names that full-text search mangles ("C++", "Node.js", ".NET", "Go" without matching "Google"). An `ILIKE` prefilter runs in SQL and a word-boundary regex confirms in Python. Short queries (≤ 3 words) are their own term; evidence queries use the requirement's normalized skill.
3. **Fuse** the ranked lists with Reciprocal Rank Fusion (k = 60). RRF needs only ranks, so cosine similarity, `ts_rank` and exact matches never have to share a scale.
4. **Rerank** (`RETRIEVAL_RERANKER=lexical`): 0.7 × normalized RRF + 0.3 × the share of query words in the chunk. With `none`, only RRF is used.
5. **Top-k** (`RETRIEVAL_TOP_K`, or the request's `top_k`), each with a **source reference** (chunk, document, section, page range, character offsets), `similarity` (only if the vector search found it), `methods` (`vector`, `keyword`, `exact`) and `matched_terms`.

Keyword and exact hits are labelled as such; they are never presented as vector hits.

`RETRIEVAL_HYBRID=false` runs vector search only. `RETRIEVAL_CANDIDATE_K` is how many candidates each method returns before fusion.

**Degraded mode:** if the embedding provider fails while answering a query, hybrid retrieval answers from keyword and exact search and returns `degraded: ["vector_unavailable"]`. Vector-only retrieval raises instead.

**Similarity threshold:** cosine scales differ by model. About 0.3 suits OpenAI `text-embedding-3-*`; the `fake` provider scores related text around 0.15–0.3, so use 0.15 with it (the tests do). Retune when changing models: run the eval with a real provider (section 6).

**Ownership** is enforced in SQL on every query; it is not an optional filter. IDs in a request only narrow the scope further, so another user's IDs match nothing, with no 403/404 difference to probe. The `user_id` always comes from the authenticated session or job, never from a request body or model output.

**LangChain:** `OwnedChunkRetriever` is a `BaseRetriever` (async: `ainvoke`), bound to one `user_id` at construction, for use in chains and graphs.

## 5. API

| Method | Path | |
|---|---|---|
| POST | `/api/v1/search` | `{query, document_type?, resume_version_ids?, job_description_ids?, section_types?, top_k?}` → results with source references; rate-limited per user (`SEARCH_REQUESTS_PER_HOUR`) |
| GET | `/api/v1/jobs/{id}/evidence?resume_version_id=&top_k=3` | for each active JD requirement, the resume passages that support it (one batched embedding call for all requirements); `409 DOCUMENT_NOT_READY` if the resume version is not indexed with the current model |
| POST | `/api/v1/resumes/{id}/versions/{vid}/reindex` | 202; re-chunk and re-embed |
| POST | `/api/v1/jobs/{id}/reindex` | 202 |

Resume version and job summaries include `indexing: {status, embedding_model, embedding_dim, chunk_count, error_code, attempt_count, embedded_at}`.

All endpoints need a verified email; POSTs need the CSRF header.

## 6. Evaluation

[`tests/fixtures/rag/eval_dataset.json`](../backend/tests/fixtures/rag/eval_dataset.json) holds:
- a corpus of 2 resumes and 3 job descriptions;
- 13 queries, each with `relevant` markers. A retrieved chunk is relevant if it contains a marker; matching ignores case and whitespace, because PDFs wrap lines.

`tests/integration/test_rag_eval.py` runs the real pipeline (upload → process → index → `/search`) and reports **Recall@K**, **Precision@K** and **MRR** ([`app/ai/rag/evaluation.py`](../backend/app/ai/rag/evaluation.py)):

```bash
cd backend && uv run pytest tests/integration/test_rag_eval.py -s
```

Results with the offline `fake` provider (k = 5, 256 dimensions), which the test enforces as floors (Recall ≥ 0.9, MRR ≥ 0.85, Precision ≥ 0.25):

| Recall@5 | Precision@5 | MRR |
|---|---|---|
| 1.000 | 0.292 | 0.962 |

Precision@5 is low by construction: most queries have one or two relevant chunks, so 0.2–0.4 is the ceiling. Recall and MRR are the meaningful numbers.

To evaluate a real model, set its `EMBEDDING_*` variables, plus `TEST_DATABASE_URL` and `TEST_REDIS_URL`, and run the same command. This calls the provider and costs money. Not yet done for OpenAI, Gemini or Hugging Face, because no keys were available.

## 7. Tests

- `tests/unit/test_rag.py`:
  - chunking: offsets, sections, pages, entry context, duplicates, oversize splitting, JD headings;
  - the embeddings wrapper: batching, wrong dimension, NaN, zero and non-list vectors, empty input, 429 retry, bounded retries, permanent errors, timeouts;
  - hashing provider properties, RRF and rerank, exact-term patterns, eval metrics.
- `tests/integration/test_rag.py` runs against real Postgres, pgvector and an ARQ worker:
  - end to end: index, search and requirement evidence with source references;
  - filters, exact terms, unrelated queries returning nothing, and validation;
  - **cross-user isolation** through the API, the service and the LangChain retriever;
  - versions indexed and scoped separately, with cascade on delete;
  - re-indexing reuses vectors, and model changes replace chunks;
  - transient failures retried and then failed, without failing the document;
  - wrong vector size and permanent errors fail at once;
  - duplicate and late jobs; degraded keyword-only search; the search rate limit; the `reembed` CLI.

## 8. Limitations

- Text outside detected sections (resume contact headers) is not indexed. This is deliberate: it is mostly PII and has no value for matching.
- Full-text search uses the English configuration; other languages fall back to vector and exact-term search.
- The lexical reranker is a heuristic. A cross-encoder reranker could slot in behind `RETRIEVAL_RERANKER` but is not implemented.
- Requirement evidence is retrieval, not judgement. The Phase 6 analysis decides matches deterministically and treats semantic hits as evidence, never as proof (see ARCHITECTURE §8 and §10).
