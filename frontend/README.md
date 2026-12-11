# Frontend

Next.js 16 (App Router) UI for AI Placement Analyzer. Architecture and design decisions: [../docs/ARCHITECTURE.md §12](../docs/ARCHITECTURE.md#12-frontend).

## Run

```bash
npm ci
npm run dev            # http://localhost:3000, API forwarded to BACKEND_URL (default http://localhost:8000)
```

Start the backend first (`docker compose up -d --build` in the repo root).

## Scripts

| Script | What it does |
|---|---|
| `npm run dev` / `build` / `start` | Develop, build (standalone output), serve |
| `npm run typecheck` | `next typegen` then `tsc --noEmit` |
| `npm run lint` | ESLint |
| `npm test` | Vitest unit and component tests (jsdom) |
| `npm run test:e2e` | Playwright: the full workflow through the UI. Needs the Docker stack and a prior `npm run build` |
| `npm run gen:api` | Regenerate `src/lib/api/schema.d.ts` from `src/lib/api/openapi.json` |

To refresh `openapi.json` after a backend change:

```bash
cd ../backend && uv run python -c "import json; from app.main import create_app; print(json.dumps(create_app().openapi(), indent=2))" > ../frontend/src/lib/api/openapi.json
cd ../frontend && npm run gen:api && npm run typecheck
```

## Conventions

- All backend calls go through `src/lib/api/client.ts` (CSRF, refresh, timeouts, error mapping) via the typed wrappers in `endpoints.ts`. Never call `fetch` elsewhere.
- No secrets and no `NEXT_PUBLIC_` variables: the browser only talks to its own origin.
- Never render API or document text as HTML. Links from the API go through `safeHref` (http and https only).
- Status is always shown with an icon and a word, never colour alone. Every chart has a data table.
- Pages with dynamic params pass the `params` promise to a client component inside `<Suspense>`; components that read search params are wrapped in `<Suspense>` too (required by `cacheComponents`).
