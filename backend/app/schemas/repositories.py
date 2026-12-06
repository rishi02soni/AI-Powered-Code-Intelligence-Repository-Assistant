from datetime import datetime, timezone
from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr, StringConstraints

Item = TypeVar("Item")
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
Ref = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
UtcDatetime = Annotated[
    datetime, AfterValidator(lambda value: value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value)
]
SourceType = Literal["github", "zip", "demo"]
JobStatus = Literal["queued", "processing", "completed", "failed"]


class Page(BaseModel, Generic[Item]):
    items: list[Item]
    total: int
    limit: int
    offset: int


class CreateGitHubRepository(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    name: Name | None = None
    branch: Ref | None = None
    github_token: SecretStr | None = Field(default=None, min_length=1, max_length=512)


class CreateZipRepository(BaseModel):
    name: Name | None = None


class ReindexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch: Ref | None = None
    ref: Ref | None = None


class RepositoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    source_type: SourceType
    source_url: str | None
    description: str | None
    is_private: bool
    default_branch: str
    indexed_commit_sha: str | None
    indexed_at: UtcDatetime | None
    file_count: int
    chunk_count: int
    created_at: UtcDatetime
    updated_at: UtcDatetime
    index_status: JobStatus | None = None


class JobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    repository_id: str
    status: JobStatus
    branch: str
    commit_sha: str | None
    stats: dict[str, Any] | None
    error: str | None
    created_at: UtcDatetime
    started_at: UtcDatetime | None
    finished_at: UtcDatetime | None


class ActivityResponse(JobResponse):
    repository_name: str


class DashboardResponse(BaseModel):
    repository_count: int
    file_count: int
    chunk_count: int
    indexing_count: int
    completed_count: int
    query_count: int
    input_tokens: int
    output_tokens: int
    recent_jobs: list[ActivityResponse]


class FileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    path: str
    language: str
    line_count: int


class LanguageResponse(BaseModel):
    name: str
    files: int


class StructureResponse(BaseModel):
    files: list[FileResponse]
    languages: list[LanguageResponse]
    commit_sha: str | None


class SourceResponse(FileResponse):
    content: str
    commit_sha: str


class SymbolResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    path: str
    name: str
    qualified_name: str
    kind: str
    start_line: int
    end_line: int
    signature: str | None
    parent_name: str | None


class DependencyResponse(BaseModel):
    id: str
    path: str
    target: str
    target_path: str | None
    kind: str
    start_line: int


class SearchResult(BaseModel):
    path: str
    line: int
    text: str


class SearchResponse(BaseModel):
    items: list[SearchResult]
    total: int
    truncated: bool = False


class GraphNode(BaseModel):
    id: str
    label: str
    kind: str
    path: str
    start_line: int


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    kind: str


class ArchitectureResponse(BaseModel):
    commit_sha: str | None
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    truncated: bool = False
