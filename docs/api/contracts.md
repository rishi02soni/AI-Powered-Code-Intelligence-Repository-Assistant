# API contracts

All routes are under `/api`. Authenticated requests use the access token returned by login or registration. Repository and conversation IDs are tenant-scoped. Examples and response models are available in the server's OpenAPI schema.

| Method and path | Input or result |
| --- | --- |
| POST /auth/register | Email, password and optional name. Returns a bearer token and user |
| POST /auth/login | Email and password. Returns a bearer token and user |
| GET /auth/me | Current user |
| POST /auth/demo | Opt-in isolated demo account with a queued sample import |
| GET /dashboard | Indexed repository counts, query usage, and recent jobs |
| POST /repositories | GitHub URL, optional branch/name/token, or multipart ZIP and name |
| GET /repositories | Paginated repository summaries |
| GET, DELETE /repositories/{id} | Repository detail or deletion |
| POST /repositories/{id}/index | Queue an indexing job for a selected ref or replacement ZIP |
| GET /repositories/{id}/index-status | Current indexing state |
| GET /repositories/{id}/structure | Indexed file paths and language breakdown |
| GET /repositories/{id}/file | Source by path and optional commit |
| GET /repositories/{id}/search | Bounded text matches with original line numbers |
| GET /repositories/{id}/branches, /repositories/{id}/commits | Branch and revision metadata |
| GET /repositories/{id}/symbols | Symbol names, kinds and source spans |
| GET /repositories/{id}/dependencies | Extracted relationships |
| GET /repositories/{id}/architecture | Graph nodes and edges with source locations |
| POST /chat | Repository, question, optional conversation, file and snapshot |
| POST /analyze, /review, /generate-tests | Same input as chat with a dedicated workflow |
| GET /conversations | Paginated conversation history |
| GET /conversations/{id} | Conversation and saved messages |
| POST /webhooks/github | Signed GitHub push notifications |

Set `stream: true` on supported AI requests to receive Server-Sent Events. The terminal completion event includes the answer, source citations and verification state. Pin source reads to the answer's commit SHA when following citations.
