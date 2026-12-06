import math
import re
from collections import Counter
from collections.abc import Hashable, Mapping, Sequence
from typing import TypeVar

_IDENTIFIER = re.compile(r"\w+", re.UNICODE)
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_STOP_WORDS = frozenset(
    "a an and are at be by can could do does for from how i in is it me of on or show "
    "that the their this to use was what when where which who why will with would you".split()
)
_Key = TypeVar("_Key", bound=Hashable)


def code_terms(text: str) -> list[str]:
    terms: list[str] = []
    for match in _IDENTIFIER.finditer(text):
        identifier = match.group().strip("_")
        if not identifier or len(identifier) > 128:
            continue
        whole = identifier.casefold()
        parts = _CAMEL_BOUNDARY.sub("_", identifier).casefold().split("_")
        terms.append(whole)
        terms.extend(part for part in parts if part and part != whole)
    return terms


def query_terms(query: str) -> list[str]:
    terms = list(dict.fromkeys(code_terms(query)))
    informative = [term for term in terms if term not in _STOP_WORDS]
    return (informative or terms)[:32]


def build_search_text(path: str, symbol_name: str | None, content: str) -> str:
    return " ".join(code_terms(f"{path}\n{symbol_name or ''}\n{content}"))


def bm25_scores(documents: Mapping[_Key, str], terms: Sequence[str]) -> dict[_Key, float]:
    if not documents or not terms:
        return {}
    lookup = set(terms)
    term_counts: dict[_Key, Counter[str]] = {}
    lengths = {}
    for key, document in documents.items():
        tokens = document.split()
        lengths[key] = len(tokens)
        term_counts[key] = Counter(token for token in tokens if token in lookup)
    average_length = sum(lengths.values()) / len(lengths) or 1
    document_frequency = Counter(
        term for counts in term_counts.values() for term in terms if term in counts
    )
    inverse_frequency = {
        term: math.log1p((len(documents) - frequency + 0.5) / (frequency + 0.5))
        for term, frequency in document_frequency.items()
    }
    scores: dict[_Key, float] = {}
    for key, counts in term_counts.items():
        length_normalizer = 1.2 * (0.25 + 0.75 * lengths[key] / average_length)
        score = sum(
            inverse_frequency[term] * (counts[term] * 2.2) / (counts[term] + length_normalizer)
            for term in terms
            if counts[term]
        )
        if score > 0:
            scores[key] = score
    return scores
