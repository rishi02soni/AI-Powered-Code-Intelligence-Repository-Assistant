import hashlib
import hmac
import io
import json
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import Session, sessionmaker

from app import main
from app.api import repositories
from app.core.config import get_settings
from app.database.session import build_engine, get_db, init_db
from app.ingestion.github import GitHubBranch, GitHubCommit, GitHubRepository
from app.models import Repository
from app.security.credentials import decrypt_credential, signing_key
from app.security.rate_limit import _local_hits
from app.workers.run import process_one


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    engine = build_engine(f"sqlite:///{tmp_path / 'api.db'}")
    factory = sessionmaker(engine, expire_on_commit=False)

    def database() -> Generator[Session, None, None]:
        with factory() as session:
            yield session

    monkeypatch.setattr(main, "init_db", lambda: init_db(engine))
    settings = get_settings()
    monkeypatch.setattr(settings, "secret_key", None)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "redis_url", None)
    monkeypatch.setattr(settings, "demo_enabled", True)
    monkeypatch.setattr(settings, "github_webhook_secret", SecretStr("test-webhook-secret"))
    signing_key.cache_clear()
    _local_hits.clear()
    app = main.create_app()
    app.dependency_overrides[get_db] = database
    with TestClient(app) as client:
        yield client, factory
    engine.dispose()
    signing_key.cache_clear()


def register(client: TestClient, alias: str) -> dict[str, str]:
    response = client.post(
        "/api/auth/register",
        json={
            "email": f"{alias}@example.com",
            "password": "sample password for the API test",
            "name": alias,
        },
    )
    assert response.status_code == 201, response.text
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def archive(files: dict[str, str]) -> bytes:
    output = io.BytesIO()
    with ZipFile(output, "w") as compressed:
        for path, content in files.items():
            compressed.writestr(path, content)
    return output.getvalue()


def test_registration_login_and_consistent_errors(api) -> None:
    client, _ = api
    auth = register(client, "developer")
    identity = client.get("/api/auth/me", headers=auth)
    assert identity.status_code == 200
    assert identity.json() == {
        "id": identity.json()["id"], "email": "developer@example.com", "name": "developer",
    }
    assert identity.headers["cache-control"] == "no-store"

    duplicate = client.post(
        "/api/auth/register",
        json={"email": "Developer@Example.com", "password": "another sample password"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["request_id"] == duplicate.headers["x-request-id"]

    good = client.post(
        "/api/auth/login",
        json={"email": "DEVELOPER@example.com", "password": "sample password for the API test"},
    )
    assert good.status_code == 200
    assert good.json()["user"] == identity.json()
    bad = client.post(
        "/api/auth/login",
        json={"email": "developer@example.com", "password": "incorrect password"},
    )
    assert bad.status_code == 401
    assert "incorrect password" not in bad.text
    invalid = client.post("/api/auth/login", json={"email": "invalid-email", "password": "short"})
    assert invalid.status_code == 422
    assert {error["field"] for error in invalid.json()["error"]["details"]} == {
        "body.email", "body.password",
    }
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer invalid"}).status_code == 401


def test_zip_index_source_graph_and_tenant_isolation(api) -> None:
    client, factory = api
    owner = register(client, "owner")
    stranger = register(client, "stranger")
    upload = client.post(
        "/api/repositories",
        headers=owner,
        files={
            "file": (
                "checkout.zip",
                archive({
                    "app.py": "from billing import settle\n\ndef checkout():\n    return settle()\n",
                    "billing.py": "def settle():\n    return 42\n",
                }),
                "application/zip",
            ),
        },
    )
    assert upload.status_code == 201, upload.text
    repo_id = upload.json()["id"]
    assert upload.json()["index_status"] == "queued"
    base = f"/api/repositories/{repo_id}"
    assert client.get(f"{base}/index-status", headers=owner).json()["status"] == "queued"
    assert process_one(factory)
    job = client.get(f"{base}/index-status", headers=owner).json()
    assert job["status"] == "completed", job
    commit = job["commit_sha"]
    files = client.get(f"{base}/structure", headers=owner).json()
    assert files["commit_sha"] == commit
    assert [file["path"] for file in files["files"]] == ["app.py", "billing.py"]

    source = client.get(f"{base}/file", headers=owner, params={"path": "app.py", "commit_sha": commit})
    assert source.status_code == 200, source.text
    assert source.json()["content"].splitlines()[2] == "def checkout():"
    search = client.get(f"{base}/search", headers=owner, params={"q": "checkout"}).json()
    assert search["items"] == [{"path": "app.py", "line": 3, "text": "def checkout():"}]
    symbols = client.get(f"{base}/symbols", headers=owner, params={"path": "app.py"}).json()
    assert symbols["items"][0]["name"] == "checkout"
    dependencies = client.get(f"{base}/dependencies", headers=owner).json()["items"]
    assert any(dep["target_path"] == "billing.py" for dep in dependencies), dependencies
    graph = client.get(f"{base}/architecture", headers=owner).json()
    assert {"checkout", "settle", "app.py"} <= {node["label"] for node in graph["nodes"]}
    assert any(edge["kind"] == "import" for edge in graph["edges"]), graph
    commits = client.get(f"{base}/commits", headers=owner)
    assert commits.status_code == 200, commits.text
    assert commits.json()[0]["sha"] == commit

    assert client.get("/api/repositories", headers=stranger).json()["items"] == []
    assert client.get("/api/dashboard", headers=owner).json()["completed_count"] == 1
    assert client.get("/api/dashboard", headers=stranger).json()["repository_count"] == 0
    for suffix in ("", "/structure", "/index-status", "/symbols", "/dependencies", "/architecture"):
        assert client.get(base + suffix, headers=stranger).status_code == 404
    assert client.get(f"{base}/file", headers=stranger, params={"path": "app.py"}).status_code == 404
    assert client.post(f"{base}/index", headers=stranger).status_code == 404
    assert client.delete(base, headers=stranger).status_code == 404
    assert client.delete(base, headers=owner).status_code == 204
    assert client.get(base, headers=owner).status_code == 404


def test_reject_invalid_archive_before_creating_repository(api) -> None:
    client, _ = api
    auth = register(client, "archiver")
    rejected = client.post(
        "/api/repositories", headers=auth,
        files={"file": ("invalid.zip", b"invalid archive", "application/zip")},
    )
    assert rejected.status_code == 422
    assert "ZIP" in rejected.json()["error"]["message"]
    assert client.get("/api/repositories", headers=auth).json()["total"] == 0


def test_demo_accounts_have_distinct_sample_repositories(api) -> None:
    client, factory = api
    first = client.post("/api/auth/demo")
    second = client.post("/api/auth/demo")
    assert first.status_code == second.status_code == 201, (first.text, second.text)
    assert first.json()["user"]["id"] != second.json()["user"]["id"]
    headers = [
        {"Authorization": "Bearer " + result.json()["access_token"]}
        for result in (first, second)
    ]
    left, right = [
        client.get("/api/repositories", headers=owner).json()["items"][0] for owner in headers
    ]
    assert left["id"] != right["id"]
    assert left["name"] == right["name"] == "Meridian Commerce"
    assert client.get(f"/api/repositories/{left['id']}", headers=headers[1]).status_code == 404
    assert process_one(factory)
    assert process_one(factory)
    for repo, owner in ((left, headers[0]), (right, headers[1])):
        structure = client.get(f"/api/repositories/{repo['id']}/structure", headers=owner)
        assert structure.status_code == 200
        assert len(structure.json()["files"]) >= 10
    graph = client.get(f"/api/repositories/{left['id']}/architecture", headers=headers[0]).json()
    by_id = {node["id"]: node for node in graph["nodes"]}
    assert any(node["kind"] == "endpoint" for node in graph["nodes"])
    assert any(
        edge["kind"] == "database"
        and by_id[edge["source"]]["label"] == "OrderLine"
        and by_id[edge["target"]]["label"] == "Order"
        for edge in graph["edges"]
    )


def test_github_private_credentials_and_signed_webhook(api, monkeypatch: pytest.MonkeyPatch) -> None:
    client, factory = api
    auth = register(client, "github")
    token = "sample-fine-grained-token"
    url = "https://github.com/example/sample"
    sha = "b" * 40

    def metadata(location, github_token):
        assert location.url == url and github_token == token
        return GitHubRepository("sample", "main", "Private test repository", True, url)

    monkeypatch.setattr(repositories, "github_repository", metadata)
    monkeypatch.setattr(repositories, "github_branches", lambda *args, **kwargs: [GitHubBranch("main", sha)])
    monkeypatch.setattr(
        repositories, "github_commits", lambda *args, **kwargs: [GitHubCommit(sha, "Commit", datetime.now(UTC))]
    )
    created = client.post("/api/repositories", headers=auth, json={"url": url, "github_token": token})
    assert created.status_code == 201, created.text
    assert token not in created.text
    repo_id = created.json()["id"]
    with factory() as db:
        stored = db.get(Repository, repo_id)
        assert stored.github_credential != token
        assert decrypt_credential(stored.github_credential) == token
    assert client.get(f"/api/repositories/{repo_id}/branches", headers=auth).json() == [
        {"name": "main", "sha": sha}
    ]
    assert client.get(f"/api/repositories/{repo_id}/commits", headers=auth).json()[0]["sha"] == sha

    raw = json.dumps(
        {"ref": "refs/heads/main", "after": sha, "repository": {"full_name": "example/sample"}}
    ).encode()
    payload = {"X-GitHub-Event": "push"}
    assert client.post("/api/webhooks/github", headers=payload, content=raw).status_code == 401
    payload["X-Hub-Signature-256"] = "sha256=" + hmac.new(
        b"test-webhook-secret", raw, hashlib.sha256
    ).hexdigest()
    webhook = client.post("/api/webhooks/github", headers=payload, content=raw)
    assert webhook.status_code == 202, webhook.text
    assert webhook.json() == {"queued": 0}


def test_local_signing_key_is_stable_under_concurrent_startup(api, tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    barrier = Barrier(6)

    def read_key(_: int) -> str:
        barrier.wait()
        return signing_key()

    with ThreadPoolExecutor(max_workers=6) as workers:
        keys = list(workers.map(read_key, range(6)))
    key_file = tmp_path / ".local-signing-key"
    assert len(set(keys)) == 1
    assert key_file.read_text() == keys[0]
    assert key_file.stat().st_mode & 0o777 == 0o600
    signing_key.cache_clear()
    assert signing_key() == keys[0]
