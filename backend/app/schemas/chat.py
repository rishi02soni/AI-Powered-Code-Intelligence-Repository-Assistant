from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.agents.contracts import Citation, Intent

Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=36)]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
CommitSHA = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9a-fA-F]{7,64}$")]


class QuestionRequest(BaseModel):
    repository_id: Identifier
    question: Question
    conversation_id: Identifier | None = None
    path: str | None = Field(default=None, max_length=700)
    commit_sha: CommitSHA | None = None
    stream: bool = False

    @field_validator("path")
    @classmethod
    def repository_relative_path(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value or value.startswith("/") or "\\" in value or any(part in {".", "..", ""} for part in value.rstrip("/").split("/")):
            raise ValueError("Use a repository-relative path")
        if any(ord(character) < 32 for character in value):
            raise ValueError("The path contains an invalid character")
        return value


class ChatResponse(BaseModel):
    conversation_id: str
    message_id: str
    mode: Intent
    answer: str
    citations: list[Citation]
    followups: list[str]
    commit_sha: str
    verified: bool
    provider: str


class ConversationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    repository_id: str
    title: str
    created_at: datetime
    updated_at: datetime


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    role: Literal["user", "assistant"]
    content: str
    citations: list[Citation]
    commit_sha: str | None
    created_at: datetime


class ConversationDetail(ConversationSummary):
    messages: list[MessageResponse]
