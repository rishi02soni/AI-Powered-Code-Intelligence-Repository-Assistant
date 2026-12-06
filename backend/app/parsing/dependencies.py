from collections import defaultdict
from pathlib import PurePosixPath
from posixpath import dirname, normpath
from typing import Iterable

_MODULE_SUFFIXES = (".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".java")
_ENTRYPOINTS = ("/__init__.py", "/index.ts", "/index.tsx", "/index.js", "/index.jsx")
_JS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")


class DependencyResolver:
    def __init__(self, available_paths: Iterable[str]) -> None:
        self.paths = set(available_paths)
        aliases: dict[str, set[str]] = defaultdict(set)
        for path in self.paths:
            parsed = PurePosixPath(path)
            if parsed.suffix not in _MODULE_SUFFIXES:
                continue
            components = parsed.with_suffix("").parts
            if components[-1] in {"__init__", "index"} and len(components) > 1:
                components = components[:-1]
            for index in range(len(components)):
                aliases[".".join(components[index:])].add(path)
        self.aliases = {module: next(iter(paths)) for module, paths in aliases.items() if len(paths) == 1}

    def _at_path(self, module: str, suffixes: tuple[str, ...]) -> str | None:
        candidates = (module, *(f"{module}{suffix}" for suffix in (*suffixes, *_ENTRYPOINTS)))
        return next((path for path in candidates if path in self.paths), None)

    def resolve(self, source_path: str, target: str, kind: str) -> str | None:
        if target.startswith(("./", "../")):
            candidate = normpath(f"{dirname(source_path)}/{target}" if dirname(source_path) else target)
            return self._at_path(candidate, _JS_EXTENSIONS)
        if target.startswith("."):
            dots = len(target) - len(target.lstrip("."))
            package = list(PurePosixPath(source_path).parent.parts)
            if dots - 1 > len(package):
                return None
            package = package[:len(package) - dots + 1]
            components = [*package, *(part for part in target[dots:].split(".") if part)]
            for length in range(len(components), len(package) - 1, -1):
                found = self._at_path("/".join(components[:length]), (".py", ".pyi"))
                if found:
                    return found
            return None
        if kind == "database":
            table = target.split(".", 1)[0]
            model = table.removesuffix("s")
            return self.aliases.get(model)

        components = target.split(".")
        for length in range(len(components), 0, -1):
            candidate = self.aliases.get(".".join(components[:length]))
            if candidate:
                return candidate
        return None


def resolve_dependency_path(
    source_path: str, target: str, kind: str, available_paths: Iterable[str]
) -> str | None:
    return DependencyResolver(available_paths).resolve(source_path, target, kind)
