from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

Intent = Literal["understand", "search", "analyze", "review", "test"]


class SourceAnchor(BaseModel):
    source: int = Field(ge=1)
    quote: str = Field(min_length=1, max_length=700)


class Claim(BaseModel):
    text: str = Field(min_length=1, max_length=2200)
    sources: list[SourceAnchor] = Field(min_length=1, max_length=3)


class Draft(BaseModel):
    claims: list[Claim] = Field(default_factory=list, max_length=8)
    followups: list[str] = Field(default_factory=list, max_length=3)
    research_query: str = Field(default="", max_length=300)


class Assessment(BaseModel):
    supported: list[int] = Field(default_factory=list, max_length=8)
    research_query: str = Field(default="", max_length=300)


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens)


class Citation(BaseModel):
    id: int
    path: str
    start_line: int
    end_line: int
    commit_sha: str
    symbol: str | None = None
    preview: str | None = None


@dataclass(frozen=True)
class VerifiedAnswer:
    answer: str
    citations: list[Citation]
    followups: list[str]
    intent: Intent
    provider: str
    verified: bool
    usage: Usage
    stages: list[dict[str, object]]
