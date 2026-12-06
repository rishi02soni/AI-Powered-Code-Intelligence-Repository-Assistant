import re
from collections.abc import Sequence
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CodeSymbol, Dependency, File, Repository
from app.parsing.dependencies import DependencyResolver
from app.repositories.snapshots import snapshot_files
from app.schemas.repositories import ArchitectureResponse, GraphEdge, GraphNode

MAX_MODULES = 120
MAX_SYMBOLS = 280
MAX_RELATIONSHIPS = 900
SQLALCHEMY_TABLENAME = re.compile(r"""(?m)^\s+__tablename__\s*=\s*["']([^"']+)["']""")


def resolve_target(
    path: str, dependency: Dependency, resolver: DependencyResolver, available: set[str]
) -> str | None:
    if dependency.target_path == path:
        return path
    inferred = resolver.resolve(path, dependency.target, dependency.kind)
    if inferred:
        return inferred
    return dependency.target_path if dependency.target_path in available else None


def module_kind(path: str) -> str:
    name = PurePosixPath(path).name.lower()
    if name in {"models.py", "schema.sql"} or "/models/" in f"/{path}":
        return "database"
    return "module"


def _table_models(db: Session, symbols: Sequence[CodeSymbol]) -> dict[str, CodeSymbol]:
    database_symbols = [symbol for symbol in symbols if symbol.kind == "database_model"]
    file_ids = {symbol.file_id for symbol in database_symbols}
    if not file_ids:
        return {}
    source_lines = {
        file_id: content.splitlines()
        for file_id, content in db.execute(
            select(File.id, File.content).where(File.id.in_(file_ids))
        )
    }
    tables = {}
    ambiguous_tables = set()
    for symbol in database_symbols:
        content = "\n".join(source_lines[symbol.file_id][symbol.start_line - 1:symbol.end_line])
        match = SQLALCHEMY_TABLENAME.search(content)
        if match:
            table = match.group(1)
            if table in tables:
                ambiguous_tables.add(table)
            tables[table] = symbol
    return {table: symbol for table, symbol in tables.items() if table not in ambiguous_tables}


def build_architecture(
    db: Session, repository: Repository, commit_sha: str | None
) -> ArchitectureResponse:
    file_query = snapshot_files(db, repository.id, commit_sha)
    files = db.execute(
        file_query.with_only_columns(File.id, File.path).order_by(File.path).limit(MAX_MODULES + 1)
    ).all()
    chosen_files = files[:MAX_MODULES]
    modules = {path: file_id for file_id, path in chosen_files}
    file_paths = {file_id: path for path, file_id in modules.items()}
    file_ids = list(file_paths)
    nodes = [
        GraphNode(id=file_id, label=PurePosixPath(path).name, kind=module_kind(path), path=path, start_line=1)
        for path, file_id in modules.items()
    ]
    symbols = db.scalars(
        select(CodeSymbol)
        .where(CodeSymbol.file_id.in_(file_ids))
        .order_by(CodeSymbol.file_id, CodeSymbol.start_line, CodeSymbol.id)
        .limit(MAX_SYMBOLS + 1)
    ).all()
    visible_symbols = symbols[:MAX_SYMBOLS]
    all_symbols = {
        (symbol.file_id, symbol.qualified_name): symbol
        for symbol in visible_symbols
    }
    short_symbols = {
        (symbol.file_id, symbol.name): symbol
        for symbol in visible_symbols
    }
    edges: list[GraphEdge] = []
    for symbol in visible_symbols:
        nodes.append(
            GraphNode(
                id=symbol.id,
                label=symbol.name,
                kind=symbol.kind,
                path=file_paths[symbol.file_id],
                start_line=symbol.start_line,
            )
        )
        parent = all_symbols.get((symbol.file_id, symbol.parent_name))
        edges.append(
            GraphEdge(
                id=f"contains:{symbol.id}",
                source=parent.id if parent else symbol.file_id,
                target=symbol.id,
                kind="contains",
            )
        )

    relationships = db.scalars(
        select(Dependency)
        .where(Dependency.file_id.in_(file_ids))
        .order_by(Dependency.file_id, Dependency.start_line, Dependency.id)
        .limit(MAX_RELATIONSHIPS + 1)
    ).all()
    available_paths = set(modules)
    resolver = DependencyResolver(available_paths)
    table_models = _table_models(db, visible_symbols)
    edge_keys: set[tuple[str, str, str]] = set()
    symbols_by_file: dict[str, list[CodeSymbol]] = {}
    for symbol in visible_symbols:
        symbols_by_file.setdefault(symbol.file_id, []).append(symbol)
    for dependency in relationships[:MAX_RELATIONSHIPS]:
        source_path = file_paths[dependency.file_id]
        table_model = None
        if dependency.kind == "database":
            table_model = table_models.get(dependency.target.rsplit(".", 1)[0])
        if table_model:
            target_module = table_model.file_id
            target_symbol = table_model
        else:
            target_path = resolve_target(source_path, dependency, resolver, available_paths)
            if target_path is None:
                continue
            target_module = modules[target_path]
            target_symbol = short_symbols.get((target_module, dependency.target.rsplit(".", 1)[-1]))
        source = dependency.file_id
        if dependency.kind != "import":
            source_symbol = min(
                (
                    symbol for symbol in symbols_by_file.get(dependency.file_id, [])
                    if symbol.start_line <= dependency.start_line <= symbol.end_line
                ),
                key=lambda symbol: symbol.end_line - symbol.start_line,
                default=None,
            )
            if source_symbol:
                source = source_symbol.id
        target = target_symbol.id if target_symbol else target_module
        edge_key = (source, target, dependency.kind)
        if source == target or edge_key in edge_keys:
            continue
        edge_keys.add(edge_key)
        edges.append(
            GraphEdge(id=dependency.id, source=source, target=target, kind=dependency.kind)
        )

    return ArchitectureResponse(
        commit_sha=commit_sha,
        nodes=nodes,
        edges=edges,
        truncated=(
            len(files) > MAX_MODULES or len(symbols) > MAX_SYMBOLS or len(relationships) > MAX_RELATIONSHIPS
        ),
    )
