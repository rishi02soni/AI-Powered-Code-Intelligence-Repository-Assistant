from dataclasses import dataclass
from heapq import heappop, heappush

from app.parsing.parser import SyntaxSymbol

MAX_CHUNK_LINES = 48
MAX_CHUNK_BYTES = 7_500


@dataclass(frozen=True, slots=True)
class SourceChunk:
    content: str
    start_line: int
    end_line: int
    symbol_name: str | None
    symbol_type: str | None


def create_chunks(content: str, symbols: list[SyntaxSymbol]) -> list[SourceChunk]:
    lines = content.splitlines(keepends=True)
    ordered = sorted(symbols, key=lambda symbol: symbol.start_line)
    active: list[tuple[int, int, int, SyntaxSymbol]] = []
    chunks: list[SourceChunk] = []
    symbol_index = 0
    first_line = 0
    previous: SyntaxSymbol | None = None
    buffer: list[str] = []
    byte_count = 0

    def flush() -> None:
        if buffer and (text := "".join(buffer)).strip():
            chunks.append(
                SourceChunk(
                    text, first_line, first_line + len(buffer) - 1,
                    previous.qualified_name[:255] if previous else None,
                    previous.kind if previous else None,
                )
            )

    for line_number, line in enumerate(lines, 1):
        while symbol_index < len(ordered) and ordered[symbol_index].start_line <= line_number:
            symbol = ordered[symbol_index]
            heappush(active, (symbol.end_line - symbol.start_line, -symbol.start_line, symbol_index, symbol))
            symbol_index += 1
        while active and active[0][3].end_line < line_number:
            heappop(active)
        owner = active[0][3] if active else None
        line_bytes = len(line.encode("utf-8"))
        if (
            owner != previous
            or len(buffer) >= MAX_CHUNK_LINES
            or byte_count + line_bytes > MAX_CHUNK_BYTES
        ):
            flush()
            buffer = []
            byte_count = 0
        if not buffer:
            first_line = line_number
        # Skip unusually long individual lines. This preserves the stored byte and line ranges.
        if line_bytes <= MAX_CHUNK_BYTES:
            buffer.append(line)
            byte_count += line_bytes
        previous = owner

    flush()
    return chunks
