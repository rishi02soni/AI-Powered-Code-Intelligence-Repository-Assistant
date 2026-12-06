from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import PurePosixPath
from stat import S_IFDIR, S_IFMT, S_IFREG
from zipfile import BadZipFile, ZipFile, ZipInfo
from zlib import error as CompressionError

from app.ingestion.errors import IngestionError

MAX_ARCHIVE_BYTES = 50 * 1024 * 1024
MAX_EXPANDED_BYTES = 350 * 1024 * 1024
MAX_INDEXED_BYTES = 40 * 1024 * 1024
MAX_SOURCE_BYTES = 512 * 1024
MAX_ARCHIVE_ENTRIES = 30_000
MAX_SOURCE_FILES = 3_000

_EXTENSIONS = {
    ".bash": "shell",
    ".c": "c",
    ".cc": "cpp",
    ".cfg": "config",
    ".conf": "config",
    ".cpp": "cpp",
    ".cs": "csharp",
    ".css": "css",
    ".go": "go",
    ".gradle": "groovy",
    ".h": "c",
    ".hpp": "cpp",
    ".htm": "html",
    ".html": "html",
    ".ini": "ini",
    ".java": "java",
    ".js": "javascript",
    ".json": "json",
    ".jsx": "jsx",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".md": "markdown",
    ".mdx": "markdown",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".php": "php",
    ".prisma": "prisma",
    ".properties": "properties",
    ".py": "python",
    ".pyi": "python",
    ".rb": "ruby",
    ".rs": "rust",
    ".rst": "rst",
    ".sh": "shell",
    ".sql": "sql",
    ".swift": "swift",
    ".tf": "terraform",
    ".toml": "toml",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".txt": "text",
    ".vue": "vue",
    ".xml": "xml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".zsh": "shell",
}
_NAMED_FILES = {
    ".dockerignore": "config",
    ".editorconfig": "config",
    ".gitignore": "config",
    "dockerfile": "dockerfile",
    "makefile": "makefile",
    "gemfile": "ruby",
    "rakefile": "ruby",
    "readme": "markdown",
}
_EXCLUDED_DIRS = {
    ".aws", ".git", ".gradle", ".idea", ".mypy_cache", ".next", ".nuxt",
    ".pytest_cache", ".ruff_cache", ".ssh", ".terraform", ".venv", "__macosx",
    "__pycache__", "build", "coverage", "dist", "node_modules", "target", "venv",
}
_EXCLUDED_NAMES = {
    "bun.lock", "composer.lock", "credentials.json", "id_dsa", "id_ed25519",
    "id_rsa", "package-lock.json", "pnpm-lock.yaml", "poetry.lock", "uv.lock",
    "yarn.lock",
}
_ARCHIVE_ERRORS = (BadZipFile, CompressionError, NotImplementedError, RuntimeError, ValueError)


@dataclass(frozen=True, slots=True)
class SourceFile:
    path: str
    language: str
    content: str
    digest: str

    @property
    def line_count(self) -> int:
        return len(self.content.splitlines())


@dataclass(frozen=True, slots=True)
class SourceArchive:
    files: list[SourceFile]
    skipped: int

    @property
    def sha(self) -> str:
        digest = sha256()
        for file in self.files:
            digest.update(file.path.encode())
            digest.update(b"\0")
            digest.update(file.digest.encode())
        return digest.hexdigest()


def _checked_entries(archive: ZipFile) -> list[tuple[str, ZipInfo]]:
    members = archive.infolist()
    if len(members) > MAX_ARCHIVE_ENTRIES:
        raise IngestionError("The archive contains too many entries.", 413)

    expanded = 0
    all_paths: set[str] = set()
    files: list[tuple[str, ZipInfo]] = []
    file_paths: set[str] = set()
    for member in members:
        original = member.orig_filename
        member_path = original[:-1] if original.endswith("/") else original
        parts = member_path.split("/")
        if (
            not member_path
            or len(member_path.encode("utf-8")) > 700
            or any(part in ("", ".", "..") for part in parts)
            or any(character in member_path for character in ("\x00", "\\", ":"))
            or any(ord(character) < 32 for character in member_path)
        ):
            raise IngestionError("The archive contains an unsafe file path.")
        if member_path in all_paths:
            raise IngestionError("The archive contains duplicate file paths.")
        all_paths.add(member_path)
        mode = S_IFMT(member.external_attr >> 16) if member.create_system == 3 else 0
        if mode not in (0, S_IFDIR, S_IFREG) or (mode == S_IFDIR and not member.is_dir()):
            raise IngestionError("The archive contains links or special files.")
        if member.flag_bits & 1:
            raise IngestionError("Encrypted ZIP members are unsupported.")
        if member.is_dir():
            continue
        expanded += member.file_size
        if expanded > MAX_EXPANDED_BYTES:
            raise IngestionError("The archive expands beyond the supported size.", 413)
        if member.file_size > 1024 * 1024 and member.file_size > 2_000 * member.compress_size:
            raise IngestionError("The archive contains an excessively compressed member.")
        files.append((member_path, member))
        file_paths.add(member_path)

    for path in all_paths:
        if any(parent.as_posix() in file_paths for parent in PurePosixPath(path).parents):
            raise IngestionError("The archive contains conflicting file and directory paths.")
    return files


def _open_zip(payload: bytes) -> ZipFile:
    if len(payload) > MAX_ARCHIVE_BYTES:
        raise IngestionError("ZIP uploads must be 50 MiB or smaller.", 413)
    return ZipFile(BytesIO(payload))


def validate_zip(payload: bytes) -> None:
    try:
        with _open_zip(payload) as archive:
            _checked_entries(archive)
    except _ARCHIVE_ERRORS as exc:
        raise IngestionError("The upload is an invalid or unsupported ZIP archive.") from exc


def _language(path: str) -> str | None:
    parsed = PurePosixPath(path)
    parts = tuple(part.lower() for part in parsed.parts)
    if any(part in _EXCLUDED_DIRS for part in parts[:-1]):
        return None
    name = parts[-1]
    if name in _EXCLUDED_NAMES or name == ".env" or name.startswith(".env."):
        return None
    if name.endswith(".min.js") or name.endswith(".min.css"):
        return None
    return _NAMED_FILES.get(name) or _EXTENSIONS.get(parsed.suffix.lower())


def read_archive(payload: bytes, *, strip_root: bool = False) -> SourceArchive:
    try:
        with _open_zip(payload) as archive:
            entries = _checked_entries(archive)
            if strip_root and entries:
                roots = {path.split("/", 1)[0] for path, _ in entries}
                if len(roots) != 1 or any("/" not in path for path, _ in entries):
                    raise IngestionError("GitHub returned an archive with an unexpected layout.")
                entries = [(path.split("/", 1)[1], member) for path, member in entries]

            files: list[SourceFile] = []
            indexed_size = 0
            for path, member in sorted(entries, key=lambda entry: entry[0]):
                language = _language(path)
                if language is None or member.file_size > MAX_SOURCE_BYTES:
                    continue
                with archive.open(member) as source:
                    content = source.read(MAX_SOURCE_BYTES + 1)
                if len(content) > MAX_SOURCE_BYTES or b"\0" in content:
                    continue
                try:
                    decoded = content.decode("utf-8-sig")
                except UnicodeDecodeError:
                    continue
                indexed_size += len(content)
                if indexed_size > MAX_INDEXED_BYTES or len(files) >= MAX_SOURCE_FILES:
                    raise IngestionError("The repository exceeds the supported indexing limits.", 413)
                files.append(SourceFile(path, language, decoded, sha256(content).hexdigest()))
    except _ARCHIVE_ERRORS as exc:
        raise IngestionError("The upload is an invalid or unsupported ZIP archive.") from exc

    if not files:
        raise IngestionError("The archive contains no supported UTF-8 source files.")
    return SourceArchive(files, len(entries) - len(files))
