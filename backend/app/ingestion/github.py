from dataclasses import dataclass
from datetime import UTC, datetime
from re import compile as compile_pattern
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.core.config import get_settings
from app.ingestion.archive import MAX_ARCHIVE_BYTES
from app.ingestion.errors import IngestionError

_OWNER = compile_pattern(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")
_REPOSITORY = compile_pattern(r"[A-Za-z0-9_.-]{1,100}")
_SHA = compile_pattern(r"[0-9a-fA-F]{40}")
_GITHUB_API = "https://api.github.com"
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}


@dataclass(frozen=True, slots=True)
class GitHubLocation:
    owner: str
    name: str

    @property
    def url(self) -> str:
        return f"https://github.com/{self.owner}/{self.name}"

    @property
    def api_url(self) -> str:
        return f"{_GITHUB_API}/repos/{self.owner}/{self.name}"


@dataclass(frozen=True, slots=True)
class GitHubRepository:
    name: str
    default_branch: str
    description: str | None
    private: bool
    url: str


@dataclass(frozen=True, slots=True)
class GitHubBranch:
    name: str
    sha: str


@dataclass(frozen=True, slots=True)
class GitHubCommit:
    sha: str
    message: str | None
    date: datetime | None


def parse_repository_url(url: str) -> GitHubLocation:
    try:
        parsed = urlsplit(url.strip())
    except ValueError as exc:
        raise IngestionError("Enter a GitHub repository URL or owner/repository.") from exc

    if parsed.scheme:
        valid = (
            parsed.scheme == "https"
            and parsed.netloc.lower() == "github.com"
            and not parsed.query
            and not parsed.fragment
        )
        if not valid:
            raise IngestionError("Enter an HTTPS repository URL hosted on github.com.")
    elif parsed.netloc or parsed.query or parsed.fragment or parsed.path.startswith("/"):
        raise IngestionError("Enter a GitHub repository URL or owner/repository.")

    parts = parsed.path.strip("/").split("/")
    if len(parts) == 2:
        owner, repository = parts
        repository = repository.removesuffix(".git")
        if (
            _OWNER.fullmatch(owner)
            and _REPOSITORY.fullmatch(repository)
            and repository not in (".", "..")
        ):
            return GitHubLocation(owner, repository)
    raise IngestionError("Enter a GitHub repository URL or owner/repository.")


def validate_ref(ref: str) -> str:
    if (
        not ref.strip()
        or len(ref) > 255
        or any(ord(character) < 32 or ord(character) == 127 for character in ref)
        or "\\" in ref
        or any(part in ("", ".", "..") for part in ref.split("/"))
    ):
        raise IngestionError("The branch or commit reference is invalid.")
    return ref


def _headers(token: str | None) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Repository-Intelligence",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        if any(character.isspace() for character in token):
            raise IngestionError("The GitHub access token is invalid.")
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(get_settings().github_api_timeout_seconds, connect=5.0),
        follow_redirects=False,
    )


def _check_response(response: httpx.Response) -> None:
    if response.is_success:
        return
    if (
        response.status_code == 429
        or response.headers.get("x-ratelimit-remaining") == "0"
        or response.headers.get("retry-after") is not None
    ):
        raise IngestionError("The GitHub API rate limit was reached. Try again later.", 429)
    if response.status_code == 401:
        raise IngestionError("GitHub rejected the access token.", 401)
    if response.status_code == 403:
        raise IngestionError("The GitHub token does not have permission to read this repository.", 403)
    if response.status_code == 404:
        raise IngestionError("GitHub could not find the repository or requested revision.", 404)
    if response.status_code == 409:
        raise IngestionError("GitHub does not have commits to index for this repository.", 409)
    raise IngestionError("GitHub returned an unexpected response.", 502)


def _request_json(
    url: str,
    token: str | None,
    client: httpx.Client | None,
    params: dict[str, str | int] | None = None,
) -> Any:
    if client is None:
        with _client() as owned_client:
            return _request_json(url, token, owned_client, params)
    try:
        response = client.get(url, headers=_headers(token), params=params, follow_redirects=False)
        _check_response(response)
        return response.json()
    except httpx.TimeoutException as exc:
        raise IngestionError("The GitHub API did not respond in time.", 504) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise IngestionError("The GitHub API response could not be read.", 502) from exc


def github_repository(
    location: GitHubLocation, token: str | None = None, *, client: httpx.Client | None = None
) -> GitHubRepository:
    raw = _request_json(location.api_url, token, client)
    try:
        canonical = parse_repository_url(raw["full_name"])
        return GitHubRepository(
            raw["name"], validate_ref(raw["default_branch"]), raw.get("description"),
            bool(raw.get("private")), canonical.url,
        )
    except (KeyError, TypeError, IngestionError) as exc:
        raise IngestionError("GitHub returned invalid repository metadata.", 502) from exc


def github_branches(
    location: GitHubLocation,
    token: str | None = None,
    *,
    limit: int = 30,
    client: httpx.Client | None = None,
) -> list[GitHubBranch]:
    data = _request_json(f"{location.api_url}/branches", token, client, {"per_page": limit})
    try:
        return [GitHubBranch(raw["name"], raw["commit"]["sha"]) for raw in data]
    except (KeyError, TypeError) as exc:
        raise IngestionError("GitHub returned invalid branch metadata.", 502) from exc


def _as_commit(raw: dict[str, Any]) -> GitHubCommit:
    sha = raw["sha"]
    if not _SHA.fullmatch(sha):
        raise ValueError("invalid sha")
    metadata = raw["commit"]
    raw_date = (metadata.get("committer") or {}).get("date")
    date = datetime.fromisoformat(raw_date).astimezone(UTC) if raw_date else None
    message = metadata.get("message")
    return GitHubCommit(sha.lower(), message[:2_000] if message else None, date)


def github_commits(
    location: GitHubLocation,
    branch: str,
    token: str | None = None,
    *,
    limit: int = 30,
    client: httpx.Client | None = None,
) -> list[GitHubCommit]:
    data = _request_json(
        f"{location.api_url}/commits", token, client, {"sha": validate_ref(branch), "per_page": limit},
    )
    try:
        return [_as_commit(raw) for raw in data]
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise IngestionError("GitHub returned invalid commit metadata.", 502) from exc


def github_commit(
    location: GitHubLocation,
    ref: str,
    token: str | None = None,
    *,
    client: httpx.Client | None = None,
) -> GitHubCommit:
    encoded_ref = quote(validate_ref(ref), safe="")
    raw = _request_json(f"{location.api_url}/commits/{encoded_ref}", token, client)
    try:
        return _as_commit(raw)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise IngestionError("GitHub returned invalid commit metadata.", 502) from exc


def _read_response(response: httpx.Response) -> bytes:
    _check_response(response)
    content_length = response.headers.get("content-length", "")
    if content_length.isdecimal() and int(content_length) > MAX_ARCHIVE_BYTES:
        raise IngestionError("The GitHub archive exceeds the 50 MiB limit.", 413)
    payload = bytearray()
    for part in response.iter_bytes(chunk_size=64 * 1024):
        payload.extend(part)
        if len(payload) > MAX_ARCHIVE_BYTES:
            raise IngestionError("The GitHub archive exceeds the 50 MiB limit.", 413)
    return bytes(payload)


def github_archive(
    location: GitHubLocation,
    sha: str,
    token: str | None = None,
    *,
    client: httpx.Client | None = None,
) -> bytes:
    if not _SHA.fullmatch(sha):
        raise IngestionError("The GitHub commit SHA is invalid.")
    if client is None:
        with _client() as owned_client:
            return github_archive(location, sha, token, client=owned_client)
    try:
        with client.stream(
            "GET", f"{location.api_url}/zipball/{sha}", headers=_headers(token),
            follow_redirects=False,
        ) as response:
            if response.status_code not in _REDIRECT_STATUSES:
                return _read_response(response)
            redirect = response.headers.get("location", "")
            parsed = urlsplit(redirect)
            if parsed.scheme != "https" or parsed.netloc != "codeload.github.com":
                raise IngestionError("GitHub returned an unexpected archive location.", 502)
        # The signed codeload URL is sufficient. Never forward the GitHub access token.
        request = httpx.Request("GET", redirect, headers={"User-Agent": "Repository-Intelligence"})
        response = client.send(request, stream=True, follow_redirects=False, auth=None)
        try:
            return _read_response(response)
        finally:
            response.close()
    except httpx.TimeoutException as exc:
        raise IngestionError("The GitHub archive download timed out.", 504) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise IngestionError("The GitHub archive could not be downloaded.", 502) from exc
