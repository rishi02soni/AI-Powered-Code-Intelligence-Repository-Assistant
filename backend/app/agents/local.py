"""Deterministic source summaries for installations without a completion provider."""

import ast
import re
import textwrap
from collections.abc import Sequence
from pathlib import PurePosixPath

from app.agents.contracts import Claim, Draft, Intent, SourceAnchor
from app.agents.test_suggestions import delegated_decision, pytest_delegation_test
from app.retrieval.lexical import code_terms, query_terms
from app.retrieval.service import Evidence

_FUNCTION = ast.FunctionDef | ast.AsyncFunctionDef
_INTERESTING_LINE = re.compile(r"\b(?:def|class|function|interface|import|return|throw|await|select|router|fetch)\b", re.I)
_DATABASE_QUESTION = re.compile(r"\b(?:database connection|database engine|session init\w*|database setup)\b", re.I)
_DATABASE_CALLS = {"create_engine", "create_async_engine", "connect", "sessionmaker", "async_sessionmaker"}
_LIFECYCLE_QUESTION = re.compile(r"\b(?:lifecycle|request flow|post request)\b", re.I)
_LIFECYCLE_DOC = re.compile(r"^#{1,6}[^\n]*(?:lifecycle|request flow)[^\n]*\n+([\s\S]+?)(?=\n\s*\n|\Z)", re.I | re.M)
_LITERAL_JAVA_METHOD = re.compile(
    r"\bpublic\s+static\s+(?:int|long|boolean|double|float|String|char)\s+(\w+)\s*\(\s*\)"
    r"\s*\{\s*return\s+(-?\d+(?:\.\d+)?[lLfFdD]?|true|false|\"[^\"\n]{0,120}\"|'[^'\n]');\s*\}"
)


def _tree(evidence: Evidence) -> ast.Module | None:
    if evidence.language.lower() not in {"python", "py"}:
        return None
    try:
        return ast.parse(textwrap.dedent(evidence.content))
    except (SyntaxError, RecursionError, ValueError):
        return None


def _source(evidence: Evidence, index: int, line: int | None = None) -> SourceAnchor:
    lines = evidence.content.splitlines()
    if line is not None and 0 < line <= len(lines) and lines[line - 1].strip():
        quote = lines[line - 1].strip()
    else:
        quote = next(
            (candidate.strip() for candidate in lines if _INTERESTING_LINE.search(candidate)),
            next((candidate.strip() for candidate in lines if candidate.strip()), ""),
        )
    return SourceAnchor(source=index, quote=quote[:680])


def _label(evidence: Evidence) -> str:
    return f"`{evidence.symbol_name or PurePosixPath(evidence.file_path).name}`"


def _call_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        root = _call_name(node.value)
        return f"{root}.{node.attr}" if root else node.attr
    return None


def _database_setup(evidence: Evidence, index: int) -> list[Claim]:
    tree = _tree(evidence)
    if tree is None:
        return []
    claims: list[Claim] = []
    for node in tree.body:
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
            continue
        name = _call_name(node.value.func)
        if not name or name.rsplit(".", 1)[-1] not in _DATABASE_CALLS:
            continue
        binding = ast.unparse(node.targets[0])
        code = "\n".join(evidence.content.splitlines()[node.lineno - 1:node.end_lineno]).strip()
        if code and len(code) <= 680:
            claims.append(Claim(
                text=f"`{evidence.file_path}` initializes `{binding}` with `{name}`.\n\n```python\n{code}\n```",
                sources=[SourceAnchor(source=index, quote=code)],
            ))
    return claims


def _lifecycle_documentation(evidence: Evidence, index: int) -> Claim | None:
    if evidence.language.lower() != "markdown" and not evidence.file_path.lower().endswith(".md"):
        return None
    rendered = _LIFECYCLE_DOC.search(evidence.content)
    if rendered and 0 < len(quote := rendered[1].strip()) <= 680:
        return Claim(
            text=f"The repository documents this request sequence.\n\n{quote}",
            sources=[SourceAnchor(source=index, quote=quote)],
        )
    return None


def _summarize(evidence: Evidence, index: int, intent: Intent, terms: set[str]) -> Claim | None:
    tree = _tree(evidence)
    label = _label(evidence)
    if tree:
        declarations = sorted(tree.body, key=lambda node: not isinstance(node, _FUNCTION | ast.ClassDef))
        for node in declarations:
            if isinstance(node, _FUNCTION):
                params = [arg.arg for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs]
                signature = f"`{node.name}({', '.join(params)})`"
                if intent == "analyze":
                    calls = sorted(
                        (
                            child for statement in node.body for child in ast.walk(statement)
                            if isinstance(child, ast.Call)
                        ),
                        key=lambda call: (call.lineno, call.col_offset),
                    )
                    described: dict[str, ast.Call] = {}
                    for call in calls:
                        if name := _call_name(call.func):
                            described.setdefault(name, call)
                    relevant = [
                        (name, call) for name, call in described.items()
                        if terms.intersection(code_terms(name.rsplit(".", 1)[-1]))
                    ][:3]
                    if relevant:
                        names = ", ".join(f"`{name}`" for name, _ in relevant)
                        return Claim(
                            text=f"{signature} calls {names}.",
                            sources=[_source(evidence, index, call.lineno) for _, call in relevant],
                        )
                    if described:
                        described = dict(list(described.items())[:6])
                        chosen = list(described.values())
                        first, last = chosen[0].lineno, chosen[-1].lineno
                        context = "\n".join(evidence.content.splitlines()[first - 1:last]).strip()
                        if len(context) <= 650:
                            sources = [SourceAnchor(source=index, quote=context)]
                            names = list(described)
                        else:
                            sources = [_source(evidence, index, call.lineno) for call in chosen[:3]]
                            names = list(described)[:3]
                        labels = ", ".join(f"`{name}`" for name in names)
                        return Claim(
                            text=f"{signature} contains these calls in source order: {labels}.",
                            sources=sources,
                        )
                behavior = "asynchronous " if isinstance(node, ast.AsyncFunctionDef) else ""
                decorators = [ast.unparse(decorator)[:120] for decorator in node.decorator_list]
                decorated = f" Decorators: {', '.join(f'`{name}`' for name in decorators)}." if decorators else ""
                return Claim(
                    text=f"{signature} is an {behavior}function.{decorated}" if behavior else
                    f"{signature} defines a function.{decorated}",
                    sources=[_source(evidence, index, node.lineno)],
                )
            if isinstance(node, ast.ClassDef):
                bases = ", ".join(ast.unparse(base)[:100] for base in node.bases)
                base_text = f" It inherits from `{bases}`." if bases else ""
                methods = [child.name for child in node.body if isinstance(child, _FUNCTION)]
                method_text = f" Methods in this excerpt: {', '.join(f'`{name}`' for name in methods[:5])}." if methods else ""
                return Claim(
                    text=f"`{node.name}` defines a class.{base_text}{method_text}",
                    sources=[_source(evidence, index, node.lineno)],
                )
            if isinstance(node, ast.Import | ast.ImportFrom) and intent == "analyze":
                return Claim(
                    text=f"`{evidence.file_path}` declares the import `{ast.unparse(node)[:160]}`.",
                    sources=[_source(evidence, index, node.lineno)],
                )
    if not evidence.content.strip():
        return None
    anchor = _source(evidence, index)
    return Claim(text=f"{label} in `{evidence.file_path}` includes this source line.\n\n```text\n{anchor.quote}\n```", sources=[anchor])


def _review(evidence: Evidence, index: int) -> list[Claim]:
    tree = _tree(evidence)
    findings: list[Claim] = []
    if tree:
        for node in ast.walk(tree):
            if isinstance(node, _FUNCTION):
                defaults = node.args.defaults + node.args.kw_defaults
                for default in defaults:
                    if isinstance(default, ast.List | ast.Set | ast.Dict):
                        findings.append(Claim(
                            text=f"**Potential shared state in `{node.name}`.** Python reuses this mutable default between calls. If the function mutates it, use a fresh value per call.",
                            sources=[_source(evidence, index, default.lineno)],
                        ))
                branches = sum(isinstance(child, ast.If | ast.For | ast.While | ast.Try | ast.Match) for child in ast.walk(node))
                if branches >= 8:
                    findings.append(Claim(
                        text=f"**Complex control flow in `{node.name}`.** The indexed excerpt contains {branches} control-flow constructs. Document the key paths and add branch-level assertions.",
                        sources=[_source(evidence, index, node.lineno)],
                    ))
            if isinstance(node, ast.ExceptHandler) and all(isinstance(child, ast.Pass) for child in node.body):
                findings.append(Claim(
                    text="**Potentially silent error handling.** This exception handler passes without reporting a failure. Confirm whether the caller can distinguish an error from success.",
                    sources=[_source(evidence, index, node.lineno)],
                ))
    return findings


def _return_literal(function: ast.FunctionDef) -> str | None:
    body = function.body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]
    if len(body) != 1 or not isinstance(body[0], ast.Return) or body[0].value is None:
        return None
    value = body[0].value
    if isinstance(value, ast.Constant) and isinstance(value.value, (str, bytes, int, float, bool, type(None))):
        rendered = repr(value.value)
        if len(rendered) < 120 and rendered not in {"inf", "-inf", "nan"}:
            return rendered
    return None


def _test(evidence: Evidence, index: int) -> Claim | None:
    path = PurePosixPath(evidence.file_path)
    tree = _tree(evidence)
    if tree:
        for function in tree.body:
            if not isinstance(function, ast.FunctionDef) or function.decorator_list:
                continue
            package_parts = [part for part in path.with_suffix("").parts if part != "__init__"]
            if package_parts and package_parts[0] == "src":
                package_parts.pop(0)
            if not package_parts or not all(part.isidentifier() for part in package_parts):
                continue
            package = ".".join(package_parts)
            if decision := delegated_decision(function):
                code = pytest_delegation_test(package, function.name, decision)
                source_lines = evidence.content.splitlines()[decision.line - 1:decision.end_line]
                quote = "\n".join(source_lines).strip()
                if len(quote) <= 680:
                    return Claim(
                        text=f"**Python unit test.** This mocks `{decision.dependency}.{decision.method}` and covers approval, rejection, and the arguments forwarded to the dependency.\n\n```python\n{code}\n```",
                        sources=[SourceAnchor(source=index, quote=quote)],
                    )
            if function.args.posonlyargs or function.args.args or function.args.kwonlyargs:
                continue
            expected = _return_literal(function)
            if expected is None:
                continue
            code = f"from {package} import {function.name}\n\n\ndef test_{function.name}_returns_documented_value():\n    assert {function.name}() == {expected}"
            return Claim(
                text=f"**Python characterization test.** This asserts the literal returned by `{function.name}`. Run it with the repository package on the import path.\n\n```python\n{code}\n```",
                sources=[_source(evidence, index, function.body[-1].lineno)],
            )
    if evidence.language.lower() == "java":
        match = _LITERAL_JAVA_METHOD.search(evidence.content)
        if match and path.stem.isidentifier():
            method, literal = match.groups()
            source_line = evidence.content.count("\n", 0, match.start()) + 1
            class_name = path.stem
            code = (
                "import org.junit.jupiter.api.Test;\n"
                "import static org.junit.jupiter.api.Assertions.assertEquals;\n\n"
                f"class {class_name}Test {{\n"
                "    @Test\n"
                f"    void {method}ReturnsDocumentedValue() {{\n"
                f"        assertEquals({literal}, {class_name}.{method}());\n"
                "    }\n}"
            )
            return Claim(
                text=f"**JUnit 5 characterization test.** Place this class in the same package as `{class_name}`.\n\n```java\n{code}\n```",
                sources=[_source(evidence, index, source_line)],
            )
    return None


def local_draft(intent: Intent, evidence: Sequence[Evidence], question: str = "") -> Draft:
    claims: list[Claim] = []
    if intent in {"search", "analyze"} and _DATABASE_QUESTION.search(question):
        for index, source in enumerate(evidence, start=1):
            claims.extend(_database_setup(source, index))
        if claims:
            return Draft(claims=claims[:4], followups=["Show callers that use the database session."])

    if intent == "review":
        for index, source in enumerate(evidence, start=1):
            claims.extend(_review(source, index))
    elif intent == "test":
        for index, source in enumerate(evidence, start=1):
            if claim := _test(source, index):
                claims.append(claim)
    if claims:
        return Draft(claims=claims[:4], followups=["Show related code and dependencies."])
    seen: set[tuple[str, str | None]] = set()
    if intent == "analyze" and _LIFECYCLE_QUESTION.search(question):
        for index, source in enumerate(evidence, start=1):
            if documentation := _lifecycle_documentation(source, index):
                claims.append(documentation)
                seen.add((source.file_path, source.symbol_name))
                break
    terms = set(query_terms(question))
    for index, source in enumerate(evidence, start=1):
        key = (source.file_path, None if intent == "understand" else source.symbol_name)
        if key not in seen and (claim := _summarize(source, index, intent, terms)):
            seen.add(key)
            claims.append(claim)
        if len(claims) == 4:
            break
    followups = ["Trace the request flow for one of these files.", "Show dependencies around the relevant symbol."]
    return Draft(claims=claims, followups=followups if claims else [])
