"""Check a running demo-enabled deployment over its public HTTP contract."""

from __future__ import annotations

import argparse
import json
import time
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Base URL of the running application")
    return parser.parse_args()


def request(
    base: str, path: str, *, token: str = "", payload: dict[str, Any] | None = None
) -> Any:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    try:
        with urlopen(Request(f"{base}{path}", data=data, headers=headers), timeout=75) as response:
            return json.load(response)
    except HTTPError as error:
        raise AssertionError(f"{path} returned {error.code}: {error.read().decode()}") from error


def run(base: str) -> None:
    request(base, "/api/health")
    demo = request(base, "/api/auth/demo", payload={})
    token = demo["access_token"]
    repos = request(base, "/api/repositories", token=token)["items"]
    assert len(repos) == 1, "Demo workspace should begin with one isolated repository"
    repository_id = repos[0]["id"]
    repo_path = f"/api/repositories/{repository_id}"

    for _ in range(120):
        job = request(base, f"{repo_path}/index-status", token=token)
        if job["status"] == "completed":
            break
        assert job["status"] != "failed", job
        time.sleep(0.5)
    else:
        raise AssertionError("Sample repository did not finish indexing")

    structure = request(base, f"{repo_path}/structure", token=token)
    assert any(f["path"] == "meridian/services/orders.py" for f in structure["files"])
    graph = request(base, f"{repo_path}/architecture", token=token)
    assert graph["nodes"] and graph["edges"], "Expected extracted architectural relationships"

    answer = request(
        base,
        "/api/chat",
        token=token,
        payload={"repository_id": repository_id, "question": "How does create_order reserve stock?"},
    )
    assert answer["verified"] and answer["citations"], answer
    for citation in answer["citations"]:
        query = urlencode({"path": citation["path"], "commit_sha": citation["commit_sha"]})
        source = request(base, f"{repo_path}/file?{query}", token=token)
        assert 1 <= citation["start_line"] <= citation["end_line"] <= len(source["content"].splitlines())
        assert source["commit_sha"] == citation["commit_sha"]

    print(f"Indexed {len(structure['files'])} files, verified {len(answer['citations'])} citations, "
          f"and received a graph with {len(graph['nodes'])} nodes and {len(graph['edges'])} edges.")


if __name__ == "__main__":
    run(parse_args().url.rstrip("/"))
