import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.agents.contracts import Citation, Claim
from app.retrieval.service import Evidence

_MODEL_REFERENCE = re.compile(r"(?<![a-zA-Z0-9_])\[\d+(?:\s*,\s*\d+)*\](?!\()")
_CODE_SPAN = re.compile(r"(```[\s\S]*?```|`[^`\n]*`)")


@dataclass(frozen=True)
class GroundedClaim:
    position: int
    text: str
    citations: tuple[Citation, ...]


def ground_claims(
    claims: Sequence[Claim],
    evidence: Sequence[Evidence],
    files: Mapping[str, str],
    commit_sha: str,
) -> list[GroundedClaim]:
    result: list[GroundedClaim] = []
    for position, claim in enumerate(claims, start=1):
        citations: list[Citation] = []
        for anchor in claim.sources:
            if not 1 <= anchor.source <= len(evidence):
                break
            source = evidence[anchor.source - 1]
            if source.commit_sha != commit_sha or source.file_path not in files:
                break
            quote = anchor.quote.strip()
            offset = source.content.find(quote) if quote else -1
            if offset < 0:
                break
            start = source.start_line + source.content.count("\n", 0, offset)
            end = start + quote.count("\n")
            original = files[source.file_path].splitlines()
            if not 1 <= source.start_line <= start <= end <= min(source.end_line, len(original)):
                break
            if quote not in "\n".join(original[start - 1:end]):
                break
            citations.append(Citation(
                id=0,
                path=source.file_path,
                start_line=start,
                end_line=end,
                commit_sha=commit_sha,
                symbol=source.symbol_name,
                preview="\n".join(original[start - 1:end])[:480],
            ))
        if citations and len(citations) == len(claim.sources):
            parts = _CODE_SPAN.split(claim.text)
            text = "".join(part if index % 2 else _MODEL_REFERENCE.sub("", part) for index, part in enumerate(parts)).strip()
            if text:
                result.append(GroundedClaim(position, text, tuple(citations)))
    return result


def render_claims(claims: Sequence[GroundedClaim]) -> tuple[str, list[Citation]]:
    rendered: list[str] = []
    seen: dict[tuple[str, int, int], Citation] = {}
    for claim in claims:
        references: list[str] = []
        for citation in claim.citations:
            identity = citation.path, citation.start_line, citation.end_line
            if identity not in seen:
                seen[identity] = citation.model_copy(update={"id": len(seen) + 1})
            reference = f"[{seen[identity].id}]"
            if reference not in references:
                references.append(reference)
        rendered.append(f"{claim.text}\n\n{' '.join(references)}")
    return "\n\n".join(rendered), list(seen.values())
