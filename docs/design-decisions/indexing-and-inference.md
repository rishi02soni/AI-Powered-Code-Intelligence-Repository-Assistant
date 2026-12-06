# Indexing and inference decisions

## Immutable source locations

A commit manifest maps paths to immutable file content. Chunk vectors and syntax results can be reused when a path and content digest are unchanged. This preserves historical citations and allows the worker to publish a new snapshot atomically.

## Retrieval before inference

Semantic similarity and BM25 contribute independently to rank fusion. Context assembly deduplicates evidence and enforces a token budget. Citation verification resolves each referenced evidence ID against the repository snapshot.

## No-key operation

Local embeddings use normalized code tokens and deterministic hashing. Local answers use retrieved evidence and rule-based formatting. Select a configured external provider for semantic model embeddings or generative reasoning. Embedding models must remain consistent between indexing and retrieval.
