# CodeAtlas

CodeAtlas indexes GitHub repositories and ZIP archives into a searchable, commit-aware source catalog. It combines syntax-derived symbols and relationships with hybrid retrieval, then routes questions, reviews, and test requests through LangGraph workflows. Citations open the original file and line range from the indexed commit.
 
## Start with Docker Compose

This route uses Docker with the Compose plugin and Python 3 for generating local credentials. From the project root, create a local configuration and start the stack.

```
cp .env.example .env
python3 - <<'PY'
from pathlib import Path
from secrets import token_hex

path = Path(".env")
configuration = path.read_text()
for key in ("SECRET_KEY", "POSTGRES_PASSWORD"):
    configuration = configuration.replace(f"{key}=\n", f"{key}={token_hex(32)}\n", 1)
path.write_text(configuration)
path.chmod(0o600)
PY
docker compose up --build --wait
``` 

Open 
```http://localhost:3000
```
and register. The same origin serves the frontend and the API. Compose starts PostgreSQL with pgvector, Redis, the Alembic migration, FastAPI, the indexing worker and Nginx. PostgreSQL data persists in the `pgdata` volume.

Set `DEMO_ENABLED=true` in `.env` and rebuild to open an isolated workspace containing Meridian Commerce. The sample includes a FastAPI orders route, inventory and payment services, auth and SQLAlchemy models. Demo access defaults to disabled.

## Develop locally

Install Python 3.12+, UV, Node.js 22+ and npm. Use the launcher from the project root.

```bash
./infra/scripts/dev.sh
# Start with a sample workspace
DEMO_ENABLED=true ./infra/scripts/dev.sh
```

This runs SQLite, a separate database-backed worker and the Vite server with a local API proxy. The API listens on port 8100 and the web app listens on port 3000. Stop the launcher with Ctrl+C. OpenAPI is available at http://127.0.0.1:8100/docs.

## Explore a repository

1. Import a public GitHub URL or upload a ZIP. For a private GitHub repository, supply a fine-grained token scoped to that repository with read access to Contents and Metadata. You can select a branch at import. The service encrypts stored GitHub credentials with a key derived from `SECRET_KEY`.
2. Watch the indexing state on the dashboard. Open the repository when the worker completes its snapshot.
3. Search file paths, source text, or symbols. Choose a result to inspect it in Monaco.
4. Ask a source question. For Meridian Commerce, try “How does create_order reserve stock?” Select a citation to open the file and lines at the answer's commit.
5. Open Architecture to see detected modules and relationships. Select a node to inspect its source.
6. Use Review for advisory findings or Tests for suggested test code. Generated tests remain text in the workspace.

On GitHub re-index, CodeAtlas resolves the selected branch to a commit, compares content digests, and reuses unchanged file versions and vectors. A completed job atomically advances the active snapshot. Deleted files disappear from the current snapshot and remain available through citations that refer to older commits.

## Configure providers and webhooks

| Variable | Default | Use |
| --- | --- | --- |
| `AI_PROVIDER` | `local` | Select `openai` or `gemini` for generative reasoning |
| `EMBEDDING_PROVIDER` | `local` | Select `openai` or `gemini` for external model embeddings |
| `OPENAI_API_KEY`, `GEMINI_API_KEY` | Empty | Supply the key for the selected service |
| `OPENAI_CHAT_MODEL`, `GEMINI_CHAT_MODEL` | See .env.example | Select the reasoning model |
| `OPENAI_EMBEDDING_MODEL`, `GEMINI_EMBEDDING_MODEL` | See .env.example | Select the 768-dimension embedding model |
| `GITHUB_WEBHOOK_SECRET` | Empty | Enable signed GitHub push events at `/api/webhooks/github` |

Local mode provides deterministic source summaries, search, dependency analysis and template-based test suggestions without external credentials. Model-backed reasoning and model embeddings are independently selectable. External reasoning receives retrieved snippets and external embedding providers receive indexed chunk text. Set the same embedding configuration on the API and worker. Change providers with a re-index so a repository has vectors for the active embedding model.

For GitHub push updates, configure the repository webhook address to reach the deployment's `/api/webhooks/github` endpoint and use the same secret. Enable the push event. The webhook follows the repository's selected branch. A push received during active indexing can require another refresh. Private imports initiated from the UI use scoped PATs.

## Verify

```bash
(cd backend && uv sync --locked && uv run pytest)
(cd frontend && npm ci && npm run build)
(cd frontend && npx playwright install chromium && npm run test:e2e)
```

Run a retrieval benchmark after indexing Meridian Commerce. The case file contains five labeled queries.

```bash
cd backend
uv run python -m app.retrieval.evaluate \
  --repository-id <indexed-meridian-id> --cases tests/fixtures/meridian_retrieval.json --k 3
```

An existing browser can be selected for the E2E suite via `CHROMIUM_PATH`. To run the HTTP release smoke test, enable demo access and start Compose first.

```bash
python3 infra/scripts/smoke.py http://localhost:3000
```

If an import fails, inspect its job error under the repository and use `docker compose logs worker` to investigate. Health is available at `/api/health`. Redis backs production rate limits and the retrieval cache.

## Implementation and limits

- Tree-sitter grammars cover Python, Java, JavaScript, and TypeScript. Other selected text formats can be searched and viewed. The graph captures static relationships and only shows language constructs the parser resolves.
- Context fit uses a bounded token estimate. Citations identify verified source excerpts. Findings and inferred behavior still require engineering review.
- Archives are capped at 50 MiB compressed, 350 MiB expanded, and 3,000 accepted source files. Sensitive file names, dependency directories and binary files are filtered before indexing.
- Review focuses on defensive static analysis. The indexer and agents never run repository code or generated tests.

See [System architecture](docs/architecture/system.md), [API contracts](docs/api/contracts.md), [Indexing and inference decisions](docs/design-decisions/indexing-and-inference.md) and [Phase checklist](TASKS.md).
