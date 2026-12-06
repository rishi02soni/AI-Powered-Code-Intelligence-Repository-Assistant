import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from time import perf_counter
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.contracts import Intent, VerifiedAnswer
from app.agents.providers import ProviderError
from app.agents.router import requests_exploit, route
from app.api.repositories import get_owned_repository
from app.core.config import get_settings
from app.database.session import get_db
from app.models import AgentExecution, Conversation, Message, UsageMetric, User, now_utc
from app.repositories.snapshots import get_snapshot_sha
from app.schemas.chat import ChatResponse, ConversationDetail, ConversationSummary, MessageResponse, QuestionRequest
from app.security.auth import current_user
from app.security.rate_limit import enforce
from app.workflows.repository import answer_question

logger = logging.getLogger(__name__)
router = APIRouter(tags=["assistant"])
DB = Annotated[Session, Depends(get_db)]
AuthUser = Annotated[User, Depends(current_user)]


@dataclass(frozen=True)
class Run:
    repository_id: str
    user_id: str
    conversation_id: str
    execution_id: str
    commit_sha: str
    history: list[dict[str, str]]
    started: float


def _conversation(db: Session, conversation_id: str, user_id: str) -> Conversation:
    conversation = db.scalar(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user_id)
    )
    if conversation is None:
        raise HTTPException(404, "Conversation not found")
    return conversation


def _begin(db: Session, payload: QuestionRequest, user: User, intent: Intent | None, request: Request) -> Run:
    started = perf_counter()
    user_id = user.id
    repository = get_owned_repository(db, payload.repository_id, user_id)
    enforce(request, "assistant", user_id, get_settings().ai_rate_limit)
    if requests_exploit(payload.question):
        raise HTTPException(422, "Ask for a defensive code review or remediation guidance")
    commit_sha = get_snapshot_sha(db, repository, payload.commit_sha)
    if not commit_sha:
        raise HTTPException(409, "Index this repository before asking questions")
    history = []
    if payload.conversation_id:
        conversation = _conversation(db, payload.conversation_id, user_id)
        if conversation.repository_id != repository.id:
            raise HTTPException(404, "Conversation not found")
        latest = db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(6)
        ).all()
        history = [{"role": item.role, "content": item.content[:1000]} for item in reversed(latest)]
        conversation.updated_at = now_utc()
    else:
        title = " ".join(payload.question.split())[:100]
        conversation = Conversation(repository_id=repository.id, user_id=user_id, title=title)
        db.add(conversation)
        db.flush()

    execution = AgentExecution(
        repository_id=repository.id,
        conversation_id=conversation.id,
        workflow=route(payload.question, intent),
        status="running",
    )
    db.add_all([
        execution,
        Message(conversation_id=conversation.id, role="user", content=payload.question, commit_sha=commit_sha),
    ])
    db.flush()
    run = Run(repository.id, user_id, conversation.id, execution.id, commit_sha, history, started)
    db.commit()
    return run


def _store_result(db: Session, run: Run, result: VerifiedAnswer) -> ChatResponse:
    conversation = db.get(Conversation, run.conversation_id)
    execution = db.get(AgentExecution, run.execution_id)
    if conversation is None or execution is None:
        raise HTTPException(404, "Conversation not found")
    duration = round((perf_counter() - run.started) * 1000)
    execution.status = "completed"
    execution.stages = result.stages
    execution.duration_ms = duration
    conversation.updated_at = now_utc()
    message = Message(
        conversation_id=run.conversation_id,
        role="assistant",
        content=result.answer,
        citations=[citation.model_dump() for citation in result.citations],
        commit_sha=run.commit_sha,
    )
    db.add_all([
        message,
        UsageMetric(
            user_id=run.user_id,
            repository_id=run.repository_id,
            operation=f"assistant_{result.intent}",
            input_tokens=result.usage.input_tokens,
            output_tokens=result.usage.output_tokens,
            duration_ms=duration,
            details={"provider": result.provider, "citations": len(result.citations), "verified": result.verified},
        ),
    ])
    db.flush()
    response = ChatResponse(
        conversation_id=run.conversation_id,
        message_id=message.id,
        mode=result.intent,
        answer=result.answer,
        citations=result.citations,
        followups=result.followups,
        commit_sha=run.commit_sha,
        verified=result.verified,
        provider=result.provider,
    )
    db.commit()
    logger.info(
        "agent_run_completed",
        extra={
            "repository_id": run.repository_id,
            "execution_id": run.execution_id,
            "duration_ms": duration,
            "input_tokens": result.usage.input_tokens,
            "output_tokens": result.usage.output_tokens,
            "citation_count": len(result.citations),
            "provider": result.provider,
        },
    )
    return response


def _store_failure(db: Session, run: Run, exc: BaseException) -> None:
    duration = round((perf_counter() - run.started) * 1000)
    error_kind = type(exc).__name__
    try:
        db.rollback()
        execution = db.get(AgentExecution, run.execution_id)
        if execution:
            execution.status = "failed"
            execution.duration_ms = duration
            execution.error = error_kind
            db.commit()
    except Exception:
        db.rollback()
        logger.error("agent_run_failure_write_failed", extra={"execution_id": run.execution_id})
    logger.warning(
        "agent_run_failed",
        extra={"execution_id": run.execution_id, "duration_ms": duration, "error_type": error_kind},
    )


async def _execute(db: Session, run: Run, payload: QuestionRequest, intent: Intent | None) -> ChatResponse:
    try:
        result = await answer_question(
            db,
            run.repository_id,
            run.commit_sha,
            payload.question,
            path=payload.path,
            history=run.history,
            intent=intent,
        )
        return _store_result(db, run, result)
    except ProviderError as exc:
        _store_failure(db, run, exc)
        raise HTTPException(502, str(exc)) from None
    except (Exception, asyncio.CancelledError) as exc:
        _store_failure(db, run, exc)
        raise


def _event(name: str, data: dict[str, object]) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _stream(db: Session, run: Run, payload: QuestionRequest, intent: Intent | None) -> AsyncIterator[str]:
    task = asyncio.create_task(_execute(db, run, payload, intent))
    try:
        yield _event("meta", {"conversation_id": run.conversation_id, "commit_sha": run.commit_sha})
        yield _event("status", {"stage": "retrieving_sources"})
        while not task.done():
            finished, _ = await asyncio.wait({task}, timeout=8)
            if not finished:
                yield ": working\n\n"
        response = task.result()
        for paragraph in re.split(r"(?<=\n\n)", response.answer):
            for offset in range(0, len(paragraph), 480):
                yield _event("delta", {"text": paragraph[offset:offset + 480]})
        yield _event("done", response.model_dump(mode="json"))
    except HTTPException as exc:
        yield _event("error", {"detail": str(exc.detail)})
    except Exception:
        yield _event("error", {"detail": "The repository assistant could not finish the request."})
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def _dispatch(
    payload: QuestionRequest, request: Request, db: Session, user: User, intent: Intent | None = None,
) -> ChatResponse | StreamingResponse:
    run = _begin(db, payload, user, intent, request)
    if payload.stream or "text/event-stream" in request.headers.get("Accept", ""):
        return StreamingResponse(
            _stream(db, run, payload, intent),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
    return await _execute(db, run, payload, intent)


@router.post("/chat", response_model=ChatResponse)
async def chat(payload: QuestionRequest, request: Request, db: DB, user: AuthUser) -> ChatResponse | StreamingResponse:
    return await _dispatch(payload, request, db, user)


@router.post("/analyze", response_model=ChatResponse)
async def analyze(payload: QuestionRequest, request: Request, db: DB, user: AuthUser) -> ChatResponse | StreamingResponse:
    return await _dispatch(payload, request, db, user, "analyze")


@router.post("/review", response_model=ChatResponse)
async def review(payload: QuestionRequest, request: Request, db: DB, user: AuthUser) -> ChatResponse | StreamingResponse:
    return await _dispatch(payload, request, db, user, "review")


@router.post("/generate-tests", response_model=ChatResponse)
async def generate_tests(payload: QuestionRequest, request: Request, db: DB, user: AuthUser) -> ChatResponse | StreamingResponse:
    return await _dispatch(payload, request, db, user, "test")


@router.get("/conversations", response_model=list[ConversationSummary])
def list_conversations(
    db: DB,
    user: AuthUser,
    repository_id: Annotated[str | None, Query(max_length=36)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Conversation]:
    statement = select(Conversation).where(Conversation.user_id == user.id)
    if repository_id is not None:
        get_owned_repository(db, repository_id, user.id)
        statement = statement.where(Conversation.repository_id == repository_id)
    return list(db.scalars(statement.order_by(Conversation.updated_at.desc(), Conversation.id).offset(offset).limit(limit)))


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def conversation_detail(
    conversation_id: str,
    db: DB,
    user: AuthUser,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ConversationDetail:
    conversation = _conversation(db, conversation_id, user.id)
    messages = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.asc(), Message.id.asc())
        .offset(offset)
        .limit(limit)
    )
    summary = ConversationSummary.model_validate(conversation)
    return ConversationDetail(**summary.model_dump(), messages=[MessageResponse.model_validate(item) for item in messages])
