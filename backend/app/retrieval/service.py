import logging
import math
import re
import time
from dataclasses import dataclass

from sqlalchemy import Row, Select, and_, func, literal_column, select
from sqlalchemy.orm import Session

from app.embeddings.service import EmbeddingError, embed_texts, embedding_identity
from app.models import CodeChunk, Commit, CommitFile, Embedding, File, Repository
from app.retrieval.cache import Ranking, get_ranking, put_ranking, ranking_key
from app.retrieval.lexical import bm25_scores, build_search_text, code_terms, query_terms

_LOGGER = logging.getLogger(__name__)
_TOKEN_PIECE = re.compile(r"\w+|[^\w\s]", re.UNICODE)
type CandidateColumns = tuple[CodeChunk, str, str]
type Candidate = Row[CandidateColumns]


@dataclass(frozen=True, slots=True)
class Evidence:
    id: str
    file_path: str
    language: str
    symbol_name: str | None
    symbol_type: str | None
    start_line: int
    end_line: int
    commit_sha: str
    content: str
    score: float


def estimate_tokens(text: str) -> int:
    return max(math.ceil(len(text.encode("utf-8")) / 3), len(_TOKEN_PIECE.findall(text)))


def _scope(repository_id: str, sha: str, path: str | None, language: str | None) -> Select[CandidateColumns]:
    statement = (
        select(CodeChunk, File.path.label("file_path"), File.language.label("language"))
        .join(File, File.id == CodeChunk.file_id)
        .join(CommitFile, CommitFile.file_id == File.id)
        .join(Commit, Commit.id == CommitFile.commit_id)
        .where(
            CodeChunk.repository_id == repository_id,
            File.repository_id == repository_id,
            Commit.repository_id == repository_id,
            Commit.sha == sha,
        )
    )
    if path:
        normalized_path = path.rstrip("/")
        prefix = normalized_path + "/"
        statement = statement.where((File.path == normalized_path) | (func.substr(File.path, 1, len(prefix)) == prefix))
    if language:
        statement = statement.where(File.language == language)
    return statement


def _cosine(vector: list[float], query_vector: list[float], query_norm: float) -> float:
    if len(vector) != len(query_vector):
        return 0.0
    norm = math.sqrt(sum(value * value for value in vector))
    if not norm:
        return 0.0
    return sum(first * second for first, second in zip(vector, query_vector)) / (norm * query_norm)


def _postgres_candidates(
    db: Session,
    scope: Select[CandidateColumns],
    terms: list[str],
    query_vector: list[float] | None,
    provider: str,
    pool_size: int,
) -> tuple[list[Candidate], dict[str, float]]:
    config = literal_column("'simple'::regconfig")
    document = func.to_tsvector(config, CodeChunk.search_text)
    lexical_ids = []
    if terms:
        # Each term came from identifier tokenization, so it cannot inject tsquery syntax.
        tsquery = func.to_tsquery(config, " | ".join(terms))
        lexical_ids = list(
            db.scalars(
                scope.with_only_columns(CodeChunk.id)
                .where(document.op("@@")(tsquery))
                .order_by(func.ts_rank_cd(document, tsquery).desc(), File.path, CodeChunk.start_line, CodeChunk.id)
                .limit(pool_size)
            )
        )

    similarities: dict[str, float] = {}
    if query_vector is not None:
        # Apply snapshot and tenant filters before nearest-neighbor search. A global HNSW
        # shortlist can miss every relevant vector for a smaller repository.
        candidates = (
            scope.with_only_columns(Embedding.chunk_id, Embedding.vector)
            .join(Embedding, and_(Embedding.chunk_id == CodeChunk.id, Embedding.provider == provider))
            .cte("snapshot_embeddings")
            .prefix_with("MATERIALIZED", dialect="postgresql")
        )
        distance = candidates.c.vector.cosine_distance(query_vector).label("distance")
        vector_results = db.execute(
            select(candidates.c.chunk_id, distance)
            .order_by(distance, candidates.c.chunk_id)
            .limit(pool_size)
        )
        threshold = 0.14 if provider.startswith("local:") else 0.0
        similarities = {str(chunk_id): 1 - value for chunk_id, value in vector_results if value < 1 - threshold}

    candidate_ids = set(lexical_ids) | set(similarities)
    if not candidate_ids:
        return [], similarities
    return list(db.execute(scope.where(CodeChunk.id.in_(candidate_ids)))), similarities


def _sqlite_candidates(
    db: Session,
    scope: Select[CandidateColumns],
    query_vector: list[float] | None,
    provider: str,
) -> tuple[list[Candidate], dict[str, float]]:
    rows = list(db.execute(scope))
    if query_vector is None or not rows:
        return rows, {}
    query_norm = math.sqrt(sum(value * value for value in query_vector))
    threshold = 0.14 if provider.startswith("local:") else 0.0
    similarities = {}
    vectors = db.execute(
        scope.with_only_columns(Embedding.chunk_id, Embedding.vector)
        .join(Embedding, and_(Embedding.chunk_id == CodeChunk.id, Embedding.provider == provider))
    )
    for chunk_id, vector in vectors:
        similarity = _cosine(vector, query_vector, query_norm)
        if similarity > threshold:
            similarities[str(chunk_id)] = similarity
    return rows, similarities


def _rank(
    rows: list[Candidate], similarities: dict[str, float], terms: list[str], pool_size: int
) -> Ranking:
    documents = {
        str(chunk.id): chunk.search_text or build_search_text(path, chunk.symbol_name, chunk.content)
        for chunk, path, _ in rows
    }
    source_order = {str(chunk.id): (path, chunk.start_line, str(chunk.id)) for chunk, path, _ in rows}
    lexical = bm25_scores(documents, terms)
    rankings = (lexical, similarities)
    scores: dict[str, float] = {}
    for ranking in rankings:
        strongest = sorted(ranking.keys() & source_order.keys(), key=lambda key: (-ranking[key], source_order[key]))[:pool_size]
        for rank, key in enumerate(strongest, start=1):
            scores[key] = scores.get(key, 0.0) + 1 / (40 + rank)

    term_set = set(terms)
    if term_set:
        for chunk, path, _ in rows:
            key = str(chunk.id)
            if key not in scores:
                continue
            document_overlap = term_set.intersection(documents[key].split())
            symbol_overlap = term_set.intersection(code_terms(chunk.symbol_name or ""))
            path_overlap = term_set.intersection(code_terms(path))
            denominator = len(term_set)
            scores[key] += (
                0.014 * len(document_overlap) + 0.012 * len(symbol_overlap) + 0.006 * len(path_overlap)
            ) / denominator
    return sorted(scores.items(), key=lambda result: (-result[1], source_order[result[0]]))[:pool_size]


def _fit_content(content: str, line_count: int, terms: list[str], budget: int) -> tuple[str, int, int] | None:
    if estimate_tokens(content) <= budget:
        return content, 0, line_count - 1

    lines = content.splitlines(keepends=True)
    if len(lines) != line_count:
        return None
    term_set = set(terms)
    weights = [len(term_set.intersection(code_terms(line))) for line in lines]
    left = 0
    cost = 0
    weight = 0
    best: tuple[int, int, int] | None = None
    for right, line in enumerate(lines):
        cost += estimate_tokens(line) + 1
        weight += weights[right]
        while left <= right and cost > budget:
            cost -= estimate_tokens(lines[left]) + 1
            weight -= weights[left]
            left += 1
        if left <= right and (best is None or (weight, right - left) > (best[0], best[2] - best[1])):
            best = weight, left, right
    if best is None:
        return None
    _, first, last = best
    snippet = "".join(lines[first : last + 1])
    if not snippet.strip():
        return None
    return snippet, first, last


def _assemble(
    ranking: Ranking,
    rows: list[Candidate],
    sha: str,
    terms: list[str],
    limit: int,
    budget: int,
) -> list[Evidence]:
    values = {str(chunk.id): (chunk, file_path, language) for chunk, file_path, language in rows}
    evidence: list[Evidence] = []
    for key, score in ranking:
        if key not in values:
            continue
        chunk, path, language = values[key]
        line_count = chunk.end_line - chunk.start_line + 1
        header_cost = estimate_tokens(f"[{path}:{chunk.start_line}-{chunk.end_line}] {chunk.symbol_name or ''}") + 8
        fitted = _fit_content(chunk.content, line_count, terms, budget - header_cost)
        if fitted is None:
            continue
        content, first, last = fitted
        start_line, end_line = chunk.start_line + first, chunk.start_line + last
        if any(
            previous.file_path == path
            and max(0, min(previous.end_line, end_line) - max(previous.start_line, start_line) + 1)
            >= 0.65 * min(previous.end_line - previous.start_line + 1, end_line - start_line + 1)
            for previous in evidence
        ):
            continue
        evidence.append(
            Evidence(key, path, language, chunk.symbol_name, chunk.symbol_type, start_line, end_line, sha, content, score)
        )
        budget -= header_cost + estimate_tokens(content)
        if len(evidence) == limit or budget <= 0:
            break
    return evidence


def retrieve(
    db: Session,
    repository_id: str,
    query: str,
    *,
    commit_sha: str | None = None,
    path: str | None = None,
    language: str | None = None,
    limit: int = 8,
    token_budget: int = 2400,
) -> list[Evidence]:
    """Rank evidence within an authorized repository snapshot. Callers enforce ownership."""
    if not query.strip() or limit < 1 or token_budget < 1:
        return []
    started = time.perf_counter()
    if commit_sha is None:
        commit_sha = db.scalar(select(Repository.indexed_commit_sha).where(Repository.id == repository_id))
    if not commit_sha:
        return []

    limit = min(limit, 32)
    pool_size = max(40, limit * 6)
    provider = embedding_identity()
    scope = _scope(repository_id, commit_sha, path, language)
    terms = query_terms(query)
    key = ranking_key(repository_id, commit_sha, query.strip(), path, language, provider, pool_size)
    ranking = get_ranking(key)
    cache_hit = ranking is not None
    if ranking is not None:
        rows = list(db.execute(scope.where(CodeChunk.id.in_([chunk_id for chunk_id, _ in ranking])))) if ranking else []
    else:
        try:
            vector = embed_texts([query.strip()], purpose="query")[0]
        except EmbeddingError as error:
            vector = None
            _LOGGER.warning("retrieval_embedding_unavailable", extra={"reason": str(error), "provider": provider})
        if db.get_bind().dialect.name == "postgresql":
            rows, similarities = _postgres_candidates(db, scope, terms, vector, provider, pool_size)
        else:
            rows, similarities = _sqlite_candidates(db, scope, vector, provider)
        ranking = _rank(rows, similarities, terms, pool_size)
        if path and len(ranking) < pool_size:
            # An explicitly selected file is useful context for a broad request such
            # as "review this file", even when the question matches no source terms.
            selected = [chunk_id for chunk_id, _ in ranking]
            scoped_context = list(
                db.execute(
                    scope.where(CodeChunk.id.not_in(selected))
                    .order_by(File.path, CodeChunk.start_line, CodeChunk.id)
                    .limit(pool_size - len(ranking))
                )
            )
            rows.extend(scoped_context)
            ranking.extend((str(chunk.id), 0.0) for chunk, _, _ in scoped_context)
        if vector is not None:
            put_ranking(key, ranking)

    evidence = _assemble(ranking, rows, commit_sha, terms, limit, token_budget)
    _LOGGER.info(
        "repository_retrieval_completed",
        extra={
            "repository_id": repository_id,
            "commit_sha": commit_sha,
            "candidate_count": len(rows),
            "result_count": len(evidence),
            "cache_hit": cache_hit,
            "latency_ms": round((time.perf_counter() - started) * 1000),
        },
    )
    return evidence
