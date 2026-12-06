import argparse
import json
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from app.retrieval.service import Evidence, retrieve


@dataclass(frozen=True, slots=True)
class EvaluationCase:
    query: str
    relevant_paths: frozenset[str]


@dataclass(frozen=True, slots=True)
class RetrievalMetrics:
    cases: int
    k: int
    recall_at_k: float
    mrr_at_k: float


def evaluate(
    cases: Sequence[EvaluationCase],
    search: Callable[[str, int], Sequence[Evidence]],
    k: int,
) -> RetrievalMetrics:
    if not 1 <= k <= 32 or not cases or any(not case.relevant_paths for case in cases):
        raise ValueError("Provide labeled evaluation cases and choose k between 1 and 32")
    recall = 0.0
    reciprocal_rank = 0.0
    for case in cases:
        found = [evidence.file_path for evidence in search(case.query, k)[:k]]
        recall += len(case.relevant_paths.intersection(found)) / len(case.relevant_paths)
        first_hit = next((rank for rank, path in enumerate(found, 1) if path in case.relevant_paths), None)
        if first_hit:
            reciprocal_rank += 1 / first_hit
    return RetrievalMetrics(len(cases), k, recall / len(cases), reciprocal_rank / len(cases))


def read_cases(path: Path) -> list[EvaluationCase]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [EvaluationCase(item["query"], frozenset(item["relevant_paths"])) for item in data]


def main() -> None:
    from app.database.session import SessionLocal

    parser = argparse.ArgumentParser(description="Evaluate ranked code evidence against labeled repository paths")
    parser.add_argument("--repository-id", required=True, help="An indexed repository UUID in the operator's database")
    parser.add_argument("--commit-sha", help="An indexed snapshot SHA, defaulting to the current snapshot")
    parser.add_argument("--cases", type=Path, required=True, help="JSON array of query and relevant_paths records")
    parser.add_argument("--k", type=int, default=5)
    args = parser.parse_args()

    with SessionLocal() as db:
        metrics = evaluate(
            read_cases(args.cases),
            lambda query, k: retrieve(db, args.repository_id, query, commit_sha=args.commit_sha, limit=k, token_budget=9600),
            args.k,
        )
    print(json.dumps(asdict(metrics), indent=2))


if __name__ == "__main__":
    main()
