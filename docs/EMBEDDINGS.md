# Embeddings: configuration, storage and changing models

## Configuration

| Variable | Meaning |
|---|---|
| `EMBEDDING_PROVIDER` | `openai`, `gemini`, `huggingface`, or `fake` (offline feature hashing for tests/dev; rejected in production) |
| `EMBEDDING_MODEL` | Provider model name, for example `text-embedding-3-small` or `gemini-embedding-001` |
| `EMBEDDING_DIM` | Vector size requested from the provider (Hugging Face models have a fixed size, e.g. MiniLM-L6 = 384) |
| `EMBEDDING_BATCH_SIZE`, `EMBEDDING_TIMEOUT_S`, `EMBEDDING_MAX_RETRIES` | Batching, per-call timeout and retries for transient errors (see [RAG.md §3](RAG.md#3-embedding-providers)) |

Startup validation (`app/core/config.py`) rejects:
- a dimension above **2000**, the pgvector limit for HNSW indexes on `vector`. Request reduced dimensions from the provider instead; both OpenAI `text-embedding-3-*` and Gemini `gemini-embedding-001` support this.
- a dimension the known model cannot produce, for example `text-embedding-ada-002` with anything other than 1536.
- a real provider without its API key.

Models not in `KNOWN_EMBEDDING_MODELS` are accepted. Their vectors are still checked before every insert.

## How vectors are stored

`document_chunks` stores the vector together with its metadata:

| Column | |
|---|---|
| `embedding` | `vector` with **no fixed size** |
| `embedding_dim` | size of this row's vector |
| `embedding_model` | model that produced it |

Guarantees:
1. **Before insert:** `app.db.vector.validate_embedding(vector, settings.embedding_dim)` rejects a wrong size, NaN or infinite values, and zero vectors.
2. **In the database:** `ck_document_chunks_embedding_consistent` enforces `vector_dims(embedding) = embedding_dim`, and requires `embedding_model` whenever a vector is present.
3. **Search indexes:** there is one partial HNSW index per dimension:
   ```sql
   CREATE INDEX ix_document_chunks_embedding_hnsw_<dim> ON document_chunks
   USING hnsw ((embedding::vector(<dim>)) vector_cosine_ops) WHERE embedding_dim = <dim>;
   ```
   Retrieval must use the same cast and filter (`embedding::vector(<dim>)`, `embedding_dim = <dim>`, `embedding_model = <model>`) for the index to be used. Vectors from different models are never compared with each other. A test checks with `EXPLAIN` that the index is used.

The initial migration creates the index for the `EMBEDDING_DIM` in effect when it runs. `/api/v1/health/ready` reports `vector_index: missing` if the configured dimension has no index. That reports `degraded`, not down: search still works, only more slowly.

## Changing the embedding model or dimension

Changing provider, model or dimension makes existing vectors incompatible with new query vectors. The analysis config hash also changes, so no stale cached analysis is reused.

1. **Check the current state:**
   ```bash
   cd backend && uv run python -m app.cli vector-status
   ```
2. **Create the index for the new dimension** (if it changes). The CLI uses `CREATE INDEX CONCURRENTLY`, so writes are not blocked:
   ```bash
   uv run python -m app.cli ensure-vector-index --dim 768
   ```
3. **Update `.env`** (`EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `EMBEDDING_DIM`) and restart the API and worker.
4. **Re-embed existing documents** with the new model. With the worker running:
   ```bash
   uv run python -m app.cli reembed --dry-run   # how many documents are outdated
   uv run python -m app.cli reembed             # mark them pending and queue index jobs
   ```
   A document is outdated when its chunks are missing, failed, or come from another model, dimension or text version. Each pass handles up to `--limit` documents per type (default 1000); re-run it until it reports 0. Until a document is re-embedded, vector search ignores its old-model chunks: keyword and exact-term search still find them, and `/jobs/{id}/evidence` answers `409 DOCUMENT_NOT_READY` for that resume. Single documents can be re-indexed through `POST …/reindex`.
5. **Drop the old index** once `vector-status` shows no chunks left for the old dimension:
   ```bash
   uv run python -m app.cli drop-vector-index --dim 1536
   ```
   The CLI refuses to drop the index for the currently configured dimension.

Changing the model while keeping the same dimension skips steps 2 and 5. Re-embedding is still required, because vectors from different models are not comparable.
