from dataclasses import dataclass
from functools import lru_cache
from re import compile as compile_pattern

import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

_SYMBOL_TYPES = {
    "class_declaration": "class",
    "class_definition": "class",
    "constructor_declaration": "constructor",
    "enum_declaration": "enum",
    "function_declaration": "function",
    "function_definition": "function",
    "generator_function_declaration": "function",
    "interface_declaration": "interface",
    "method_declaration": "method",
    "method_definition": "method",
    "record_declaration": "class",
    "type_alias_declaration": "type",
}
_MEMBER_TYPES = {
    "attribute", "field_access", "identifier", "member_expression", "scoped_identifier",
    "this", "type_identifier",
}
_SYMBOL_NAMES = _MEMBER_TYPES | {"property_identifier"}
_DECLARATIONS = {"arrow_function", "function_expression", "generator_function"}
_IMPORT_NODE_TYPES = {"import_declaration", "import_from_statement", "import_statement"}
_RELATIONSHIP = {"ForeignKey", "relationship"}
_PY_DATABASE_BASES = {"Base", "DeclarativeBase", "Model", "SQLModel"}
_ROUTE = compile_pattern(r"\.(get|post|put|patch|delete|options|head|api_route|websocket)\s*\(")
_JAVA_ROUTE = compile_pattern(r"@(Get|Post|Put|Patch|Delete|Request)Mapping\b")
_SYMBOL_LIMIT = 4_000
_DEPENDENCY_LIMIT = 1_200


@dataclass(frozen=True, slots=True)
class SyntaxSymbol:
    name: str
    qualified_name: str
    kind: str
    start_line: int
    end_line: int
    signature: str
    parent_name: str | None


@dataclass(frozen=True, slots=True)
class SyntaxDependency:
    target: str
    kind: str
    start_line: int
    target_path: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedCode:
    symbols: list[SyntaxSymbol]
    dependencies: list[SyntaxDependency]
    has_syntax_tree: bool


@lru_cache(maxsize=5)
def _grammar(language: str) -> Language | None:
    factory = {
        "python": tree_sitter_python.language,
        "java": tree_sitter_java.language,
        "javascript": tree_sitter_javascript.language,
        "jsx": tree_sitter_javascript.language,
        "typescript": tree_sitter_typescript.language_typescript,
        "tsx": tree_sitter_typescript.language_tsx,
    }.get(language)
    return Language(factory()) if factory else None


def _text(node: Node | None) -> str:
    if node is None:
        return ""
    content = node.text
    return content.decode("utf-8", errors="replace") if content else ""


def _end_line(node: Node) -> int:
    row, column = node.end_point
    return max(node.start_point.row + 1, row + bool(column))


def _signature(node: Node, body: Node | None) -> str:
    raw = node.text or b""
    if body:
        raw = raw[:body.start_byte - node.start_byte]
    return raw[:2_048].decode("utf-8", errors="ignore").strip()


def _base_types(node: Node) -> list[Node]:
    parents: list[Node] = []
    python_bases = node.child_by_field_name("superclasses")
    if python_bases:
        parents.extend(child for child in python_bases.named_children if child.type != "keyword_argument")
    for child in node.named_children:
        if child.type == "superclass":
            parents.extend(child.named_children)
        elif child.type in {"super_interfaces", "extends_interfaces"}:
            for type_list in child.named_children:
                parents.extend(type_list.named_children)
        elif child.type == "class_heritage":
            for clause in child.named_children:
                parents.extend(clause.named_children)
    return parents


def _symbol(
    node: Node, language: str, parent: SyntaxSymbol | None
) -> SyntaxSymbol | None:
    kind = _SYMBOL_TYPES.get(node.type)
    body = node.child_by_field_name("body")
    if node.type == "variable_declarator":
        value = node.child_by_field_name("value")
        if value and value.type in _DECLARATIONS:
            kind = "function"
            body = value.child_by_field_name("body")
    if kind is None:
        return None
    name_node = node.child_by_field_name("name")
    if name_node is None or name_node.type not in _SYMBOL_NAMES:
        return None

    span = node
    if language == "python" and node.parent and node.parent.type == "decorated_definition":
        span = node.parent
    signature = _signature(span, body)
    if language == "python":
        if kind == "function" and span != node and any(
            _ROUTE.search(_text(decorator)) for decorator in span.children if decorator.type == "decorator"
        ):
            kind = "endpoint"
        elif kind == "function" and parent and parent.kind in {"class", "database_model"}:
            kind = "method"
        elif kind == "class" and any(
            _text(base).split(".")[-1] in _PY_DATABASE_BASES for base in _base_types(node)
        ):
            kind = "database_model"
    elif language == "java":
        if kind == "method" and _JAVA_ROUTE.search(signature):
            kind = "endpoint"
        elif kind == "class" and "@Entity" in signature:
            kind = "database_model"
    name = _text(name_node)[:255]
    parent_name = parent.qualified_name if parent else None
    qualified = f"{parent_name}.{name}" if parent_name else name
    return SyntaxSymbol(
        name, qualified[:700], kind, span.start_point.row + 1, _end_line(span), signature, parent_name,
    )


def _python_imports(node: Node) -> list[tuple[str, str]]:
    module = _text(node.child_by_field_name("module_name"))
    imports = []
    for imported in node.children_by_field_name("name"):
        alias = imported.child_by_field_name("alias")
        name = _text(imported.child_by_field_name("name") if alias else imported)
        if module:
            separator = "" if module.endswith(".") else "."
            target = f"{module}{separator}{name}"
            local = _text(alias) or name
        else:
            target = name
            local = _text(alias) or name.split(".", 1)[0]
        if target and local:
            imports.append((local, target))
    if module and not imports:
        imports.append(("*", module))
    return imports


def _imports(node: Node, language: str) -> list[tuple[str, str]]:
    if language == "python":
        return _python_imports(node)
    if language == "java":
        imported = next((child for child in node.named_children if child.type == "scoped_identifier"), None)
        target = _text(imported)
        return [(target.rsplit(".", 1)[-1], target)] if target else []

    source = _text(node.child_by_field_name("source")).strip("'\"")
    if not source:
        return []
    clause = next((child for child in node.named_children if child.type == "import_clause"), None)
    if clause is None:
        return [("", source)]

    imports: list[tuple[str, str]] = []
    for child in clause.named_children:
        if child.type == "identifier":
            imports.append((_text(child), source))
        elif child.type == "namespace_import":
            imports.append((_text(child.named_children[-1]), source))
        elif child.type == "named_imports":
            for specifier in child.named_children:
                local = specifier.child_by_field_name("alias") or specifier.child_by_field_name("name")
                imports.append((_text(local), source))
    return imports or [("", source)]


def _call_target(node: Node) -> str:
    if node.type in {"call", "call_expression"}:
        function = node.child_by_field_name("function")
        if function and function.type in _MEMBER_TYPES:
            return _text(function)
    if node.type == "method_invocation":
        object_node = node.child_by_field_name("object")
        name = _text(node.child_by_field_name("name"))
        if object_node is None:
            return name
        if object_node.type in _MEMBER_TYPES:
            return f"{_text(object_node)}.{name}"
    if node.type in {"object_creation_expression", "new_expression"}:
        name = node.child_by_field_name("type") or node.child_by_field_name("constructor")
        return _text(name)
    return ""


def _imported_target(name: str, aliases: dict[str, str], language: str) -> str:
    prefix, separator, suffix = name.partition(".")
    imported = aliases.get(prefix)
    if imported is None:
        return name
    # An unaliased Python module import binds the leading package name.
    if language == "python" and imported.startswith(f"{prefix}."):
        return name
    # JavaScript imports identify the target module even when the member is called through an object.
    if language in {"javascript", "jsx", "typescript", "tsx"}:
        return imported
    return f"{imported}{separator}{suffix}"


def parse_code(content: str, language: str, path: str) -> ParsedCode:
    grammar = _grammar(language)
    if grammar is None:
        return ParsedCode([], [], False)
    root = Parser(grammar).parse(content.encode("utf-8")).root_node
    stack: list[tuple[Node, SyntaxSymbol | None]] = [(root, None)]
    symbols: list[SyntaxSymbol] = []
    dependencies: list[SyntaxDependency] = []
    aliases: dict[str, str] = {}
    references: list[tuple[str, str, int, str | None]] = []

    while stack:
        node, parent = stack.pop()
        symbol = _symbol(node, language, parent)
        if symbol and len(symbols) < _SYMBOL_LIMIT:
            symbols.append(symbol)
            for base in _base_types(node):
                references.append((_text(base), "inheritance", node.start_point.row + 1, symbol.parent_name))
        scope = symbol or parent
        if len(dependencies) < _DEPENDENCY_LIMIT and node.type in _IMPORT_NODE_TYPES:
            bindings = _imports(node, language)
            aliases.update((local, target) for local, target in bindings if local not in {"", "*"})
            dependencies.extend(
                SyntaxDependency(target[:700], "import", node.start_point.row + 1)
                for target in dict.fromkeys(target for _, target in bindings)
            )
        if len(references) < _DEPENDENCY_LIMIT:
            target = _call_target(node)
            if target:
                line = node.start_point.row + 1
                scope_name = scope.qualified_name if scope else None
                references.append((target, "call", line, scope_name))
                short_target = target.rsplit(".", 1)[-1]
                if language == "python" and short_target in _RELATIONSHIP | {"Depends"}:
                    arguments = node.child_by_field_name("arguments")
                    argument = arguments.named_child(0) if arguments else None
                    if argument and short_target == "Depends" and argument.type in _MEMBER_TYPES:
                        references.append((_text(argument), "call", line, scope_name))
                    elif argument and argument.type == "string" and short_target in _RELATIONSHIP:
                        references.append((_text(argument).strip("'\""), "database", line, scope_name))
        stack.extend((child, scope) for child in reversed(node.named_children))

    names = {symbol.qualified_name for symbol in symbols}
    deduplicated = set(dependencies)
    for name, kind, line, scope in references:
        if not name or len(dependencies) >= _DEPENDENCY_LIMIT:
            continue
        target = _imported_target(name, aliases, language)
        local = target in names
        is_member = target.startswith(("self.", "cls.", "this."))
        if scope and (is_member or (name == target and "." not in name)):
            components = scope.split(".")
            member = target.partition(".")[2] if is_member else target
            for length in range(len(components), 0, -1):
                reference = ".".join([*components[:length], member])
                if reference in names:
                    target = reference
                    local = True
                    break
        dependency = SyntaxDependency(target[:700], kind, line, path if local else None)
        if dependency not in deduplicated:
            dependencies.append(dependency)
            deduplicated.add(dependency)
    return ParsedCode(symbols, dependencies[:_DEPENDENCY_LIMIT], True)
