from typing import Annotated

from fastapi import APIRouter, Header, Request

from app.ingestion.webhooks import parse_github_push, queue_github_push, verify_github_signature
from app.security.auth import Database

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/github", status_code=202)
async def github_webhook(
    request: Request,
    db: Database,
    x_hub_signature_256: Annotated[str | None, Header()] = None,
    x_github_event: Annotated[str | None, Header()] = None,
) -> dict[str, int]:
    payload = await request.body()
    verify_github_signature(payload, x_hub_signature_256)
    if x_github_event != "push":
        return {"queued": 0}
    push = parse_github_push(payload)
    if push is None:
        return {"queued": 0}
    count = queue_github_push(db, push)
    db.commit()
    return {"queued": count}
