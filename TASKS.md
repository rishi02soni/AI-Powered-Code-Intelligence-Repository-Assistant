# CodeAtlas implementation plan

The starting Cloud workspace contained the project brief and no existing checkout or application. CodeAtlas is a repository inspection workspace with an authenticated FastAPI API, a durable indexing worker and a React client.

## Phases

| Phase | Deliverables | Verification |
| --- | --- | --- |
| 1. Foundation | Runtime and containers, relational schema, migrations, authentication and tenant isolation | Run migrations, API auth and ownership tests, Compose configuration |
| 2. Ingestion | GitHub archive and metadata integration, ZIP validation, queued jobs, immutable commit snapshots | Validate public GitHub import, worker transitions and archive rejection |
| 3. Code intelligence | Tree-sitter parsing, normalized symbols and dependencies, line-addressable chunks | Run parser, chunking and incremental indexing tests |
| 4. Retrieval | Embedding providers, pgvector search, BM25, rank fusion, caching and context budgets | Run retrieval tests and evaluate Recall@K/MRR |
| 5. Agents | LangGraph routing, specialist workflows and citation verification | Run mocked-provider and citation tests |
| 6. API | Authenticated query, review, generation and conversation APIs with SSE | Run API and streaming integration tests |
| 7. Workspace | Dashboard, imports, explorer, Monaco and assistant UI | Build frontend and run browser flows |
| 8. Architecture | Dependency graph with source navigation | Verify graph nodes, edges and source jumps in browser |
| 9. Release checks | CI, architecture and API docs, operability and production Compose | Run Python suite, browser suite and a Compose startup smoke test |

## Checklist

- [x] Phase 1
- [x] Phase 2
- [x] Phase 3
- [x] Phase 4
- [x] Phase 5
- [x] Phase 6
- [x] Phase 7
- [x] Phase 8
- [x] Phase 9

## Delivery decisions

- PostgreSQL with pgvector is the deployment database. SQLite and deterministic embeddings make it possible to develop and exercise the application without third-party accounts.
- The worker uses a durable database queue. An immutable commit manifest links to content-addressed file versions so incremental indexing can reuse previous parser and embedding results.
- The no-key assistant uses deterministic source summaries. OpenAI and Gemini are opt-in reasoning providers. Every mode uses the same retrieved evidence and citation validation.
- CodeAtlas treats archives, source comments and external model output as untrusted data. Source and generated tests are displayed as text. The worker does not execute repository code.

## Phase verification log

### Phase 1

- Added `backend/app/database`, `backend/app/models`, `backend/app/security`, auth and dashboard endpoints, Alembic revision 0001, and the local and Compose launchers.
- Applied the migration to SQLite and PostgreSQL 17 with pgvector. PostgreSQL and Redis services reached healthy status under Compose.
- Run `cd backend && uv run alembic upgrade head` to apply the migration with the active database configuration.

### Phases 2 and 3

- Added `backend/app/ingestion`, `backend/app/workers`, `backend/app/parsing`, `backend/app/chunking` and the Meridian Commerce fixture. Indexing publishes immutable snapshots and keeps prior versions addressable by commit.
- The live GitHub import of `pallets/itsdangerous` indexed 44 files and 222 chunks. A second index reused all 44 files and generated zero new embeddings. Tested sample chunks matched their original source slices.
- Run `python3 infra/scripts/smoke.py http://localhost:3000` against a demo-enabled deployment.

### Phase 4

- Added `backend/app/embeddings`, `backend/app/retrieval`, the labeled Meridian dataset, and provider and retrieval tests. Search scopes by repository and snapshot before ranking.
- SQLite and PostgreSQL both reached Recall@3 of 1.000 and MRR@3 of 0.867 on five labeled sample queries. Verified Redis cache reuse.
- Run `cd backend && uv run pytest -q -s tests/test_embeddings.py tests/test_retrieval.py`.

### Phases 5 and 6

- Added `backend/app/agents`, `backend/app/workflows`, the chat/conversation endpoints and the repository analysis routes. AI endpoints expose JSON and SSE with the same terminal result.
- Passed mocked-provider, routing, bounded retry, citation verification, streaming, persistence, and tenancy checks. The PostgreSQL smoke run verified five source citations.
- Run `cd backend && uv run pytest -q tests/test_agent_workflow.py`.

### Phase 7

- Added the React application in `frontend/src`, including dashboard, authentication, settings, import dialogs, and the repository workspace. Monaco, React Flow, and syntax highlighting use local build assets.
- Desktop and 390px Chromium checks passed. Browser tests cover registration, ZIP import, API-backed indexing, sign-in, file navigation, and streaming chat with line highlights.
- Run `cd frontend && npm run build` and `cd frontend && npm run test:e2e`. Set `CHROMIUM_PATH` to use an installed Chromium executable.

### Phase 8

- Added `backend/app/repositories/architecture.py` and `frontend/src/components/workspace/ArchitecturePane.tsx`. The graph supports type filters, zoom, module and symbol relationships, and source jumps.
- Verified a graph node opens its indexed source in Chromium. The browser suite includes this flow.

### Phase 9

- Added `README.md`, `.env.example`, `compose.yaml`, the runtime images, release smoke script, and GitHub Actions verification. The deployment includes an explicit migration service and separate API and indexing processes.
- Passed 49 backend tests and two Chromium browser tests. The frontend production build completed and the npm runtime dependency audit reported zero advisories at verification time.
- Started the complete Compose deployment, including PostgreSQL 17 with pgvector and Redis. The end-to-end smoke indexed 15 files, checked seven commit-pinned citations, and loaded 44 architecture nodes with 86 edges. The Cloud run used the managed proxy CA and compacted local image layers to fit Docker's storage.
- Run `docker compose up --build --wait` from the root after configuring `.env`. With demo access enabled, run `python3 infra/scripts/smoke.py http://localhost:3000`. Use `cd backend && uv run pytest -q` and `cd frontend && npm run test:e2e` for the suites.
- Hosted OpenAI and Gemini calls and private GitHub imports were tested with mocked transport. The live deployment used the local provider and exercised a public GitHub repository.
