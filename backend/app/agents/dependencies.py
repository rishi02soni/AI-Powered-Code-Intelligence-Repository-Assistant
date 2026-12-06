import re
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.contracts import Claim, SourceAnchor
from app.models import CodeSymbol, Dependency, File
from app.parsing.dependencies import DependencyResolver
from app.repositories.snapshots import snapshot_files
from app.retrieval.service import Evidence, code_terms

_CYCLE = re.compile(r"\b(?:circular|cycles?)\b", re.I)
_CALLER = re.compile(r"\b(?:callers?|calls?|depends? on|depend on|break|uses?)\b", re.I)
_IMPORT = re.compile(r"\b(?:dependency|dependencies|imports?|dependents?)\b", re.I)
_MAX_RELATIONSHIPS = 20000


@dataclass(frozen=True)
class Relationship:
    source: str
    target: str
    target_name: str
    kind: str
    line: int


@dataclass(frozen=True)
class GraphEvidence:
    relation: Relationship
    evidence: Evidence
    source_symbol: str | None


@dataclass(frozen=True)
class DependencyContext:
    relationships: list[GraphEvidence]
    note: str = ""


def _find_cycle(relationships: Sequence[Relationship]) -> list[Relationship]:
    adjacency: dict[str, list[Relationship]] = defaultdict(list)
    for relation in relationships:
        if relation.kind == "import" and relation.source != relation.target:
            adjacency[relation.source].append(relation)

    explored: set[str] = set()
    for root in sorted(adjacency):
        if root in explored:
            continue
        active = {root: 0}
        traversal: list[Relationship] = []
        stack: list[tuple[str, Iterator[Relationship]]] = [(root, iter(adjacency[root]))]
        while stack:
            node, edges = stack[-1]
            relation = next(edges, None)
            if relation is None:
                explored.add(node)
                del active[node]
                stack.pop()
                if traversal:
                    traversal.pop()
                continue
            if relation.target in active:
                return [*traversal[active[relation.target]:], relation]
            if relation.target not in explored:
                active[relation.target] = len(traversal) + 1
                traversal.append(relation)
                stack.append((relation.target, iter(adjacency.get(relation.target, []))))
    return []


def dependency_context(
    db: Session,
    repository_id: str,
    sha: str,
    question: str,
    path: str | None,
    candidates: Sequence[Evidence],
) -> DependencyContext:
    cycle = bool(_CYCLE.search(question))
    incoming = bool(_CALLER.search(question))
    if not (cycle or incoming or _IMPORT.search(question)):
        return DependencyContext([])

    files = snapshot_files(db, repository_id, sha)
    file_paths = dict(db.execute(files.with_only_columns(File.id, File.path)).tuples().all())
    if not file_paths:
        return DependencyContext([])
    resolver = DependencyResolver(file_paths.values())
    statement = select(Dependency).where(Dependency.file_id.in_(file_paths))
    if cycle:
        statement = statement.where(Dependency.kind == "import")
    dependencies = db.scalars(
        statement.order_by(Dependency.file_id, Dependency.start_line, Dependency.id).limit(_MAX_RELATIONSHIPS + 1)
    ).all()
    relationships: list[Relationship] = []
    for dependency in dependencies[:_MAX_RELATIONSHIPS]:
        source = file_paths[dependency.file_id]
        target = resolver.resolve(source, dependency.target, dependency.kind) or dependency.target_path
        if target in resolver.paths:
            relationships.append(Relationship(source, target, dependency.target, dependency.kind, dependency.start_line))

    note = ""
    if cycle:
        selected = _find_cycle(relationships)
        if selected:
            cycle_size = len(selected)
            note = f"Detected a circular import with {cycle_size} links. The following links are present in the indexed source."
        else:
            coverage = "within the scanned import edges" if len(dependencies) > _MAX_RELATIONSHIPS else "among the resolved internal imports"
            note = f"The dependency scan found no circular imports {coverage}."
            return DependencyContext([], note)
    else:
        requested_names = set(code_terms(question))
        candidates_by_name = [
            candidate.file_path for candidate in candidates
            if requested_names.intersection(code_terms(PurePosixPath(candidate.file_path).stem))
        ]
        focused = set(candidates_by_name[:3] or [candidate.file_path for candidate in candidates[:1]])
        if path:
            focused = {file_path for file_path in resolver.paths if file_path == path or file_path.startswith(path.rstrip("/") + "/")}
        selected = sorted(
            [
                relation for relation in relationships
                if relation.source != relation.target and (
                    relation.target in focused if incoming else relation.source in focused or relation.target in focused
                )
            ],
            key=lambda relation: (relation.kind != "call", relation.source, relation.line),
        )
    if not selected:
        return DependencyContext([])

    selected = selected[:6]
    sources = set(relation.source for relation in selected)
    content = {file.path: file for file in db.scalars(files.where(File.path.in_(sources)))}
    symbols: dict[str, list[CodeSymbol]] = defaultdict(list)
    for symbol in db.scalars(select(CodeSymbol).where(CodeSymbol.file_id.in_([file.id for file in content.values()]))):
        symbols[symbol.file_id].append(symbol)
    result: list[GraphEvidence] = []
    for relation in selected:
        source = content.get(relation.source)
        if source is None:
            continue
        lines = source.content.splitlines()
        if not 1 <= relation.line <= len(lines):
            continue
        line = lines[relation.line - 1].strip()
        if line:
            snippet = Evidence(
                f"dependency:{relation.source}:{relation.line}",
                relation.source,
                source.language,
                None,
                None,
                relation.line,
                relation.line,
                sha,
                lines[relation.line - 1],
                1.0,
            )
            symbol = min(
                (
                    item for item in symbols[source.id]
                    if item.kind in {"function", "method", "endpoint"}
                    and item.start_line <= relation.line <= item.end_line
                ),
                key=lambda item: item.end_line - item.start_line,
                default=None,
            )
            result.append(GraphEvidence(relation, snippet, symbol.qualified_name if symbol else None))
    return DependencyContext(result, note)


def relationship_claims(context: DependencyContext, evidence: Sequence[Evidence]) -> list[Claim]:
    indices = {source.id: position for position, source in enumerate(evidence, start=1)}
    claims: list[Claim] = []
    for item in context.relationships:
        if item.evidence.id not in indices:
            continue
        relation = item.relation
        kind = "statically resolved call" if relation.kind == "call" else f"resolved {relation.kind}"
        origin = f"`{item.source_symbol}` in `{relation.source}`" if item.source_symbol else f"`{relation.source}`"
        claims.append(Claim(
            text=f"{origin} has a {kind} to `{relation.target_name}` in `{relation.target}`.",
            sources=[SourceAnchor(source=indices[item.evidence.id], quote=item.evidence.content.strip()[:660])],
        ))
    if claims and context.note:
        claims[0].text = f"{context.note}\n\n{claims[0].text}"
    return claims
