# System architecture

```mermaid
flowchart LR
    Web[React workspace] --> API[FastAPI]
    API --> Pg[(PostgreSQL + pgvector)]
    API --> Redis[(Redis)]
    Pg --> Worker[Indexing worker]
    GitHub[GitHub REST API] --> Worker
    ZIP[ZIP upload] --> API
    Worker --> Parser[Tree-sitter + code chunking]
    Parser --> Embed[Embedding provider]
    Embed --> Pg
    API --> Search[BM25 + vector retrieval]
    Search --> Pg
    Search --> Graph[LangGraph workflows]
    Graph --> LLM[Local / OpenAI / Gemini]
    Graph --> Verify[Citation verification]
    Verify --> API
```

The API authorizes requests against repository ownership before reading or mutating state. Index jobs run independently of the API. A job publishes a commit only after its snapshot is complete. Each source link includes the commit SHA and an inclusive line range, so a later index refresh does not invalidate a conversation citation.

## Database entities

| Entity | Responsibility |
| --- | --- |
| Users | Account identity and password hash |
| Repositories and branches | Tenant ownership, origin metadata and current branch/head |
| Commits and commit files | Immutable source manifests |
| Files | Versioned path, digest, language and source |
| Code chunks and embeddings | Source spans and model-specific searchable vectors |
| Code symbols and dependencies | Syntax-derived locations and relationships |
| Conversations and messages | Repository-scoped dialogue, modes and citations |
| Indexing jobs | Durable import status and outcome |
| Agent executions and usage metrics | Workflow activity, runtime and provider usage |

## Trust boundaries

| Risk | Control |
| --- | --- |
| Cross-account data access | Scope repository, conversation and source lookups to the authenticated owner |
| Untrusted archives | Validate size, entry types, paths and decompression limits. Process archives without unpacking files onto the host |
| Repository credentials | Accept GitHub tokens only when needed. Encrypt persisted credentials and exclude them from API responses and logs |
| Untrusted source and prompts | Keep code in evidence context, constrain citation IDs to verified source spans and avoid running repository code |
| Expensive operations | Bound ingestion, retrieval, context and workflow retries. Rate-limit imports and AI requests |
| Third-party provider data sharing | Default to local processing. Document that configured external providers receive source snippets used for embeddings and answers |
