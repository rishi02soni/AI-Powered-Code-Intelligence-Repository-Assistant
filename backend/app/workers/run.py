import argparse
import logging
import signal
from threading import Event
from time import perf_counter

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import configure_logging
from app.database.session import SessionLocal, init_db
from app.embeddings.service import EmbeddingError
from app.ingestion.errors import IngestionError
from app.workers.indexer import run_index
from app.workers.queue import ClaimLost, claim_next, fail_claim

_LOGGER = logging.getLogger(__name__)


def process_one(factory: sessionmaker[Session] = SessionLocal) -> bool:
    claim = claim_next(factory)
    if claim is None:
        return False

    started = perf_counter()
    details = {"job_id": claim.job_id, "attempt": claim.attempt}
    _LOGGER.info("indexing_started", extra=details)
    try:
        stats = run_index(factory, claim)
    except ClaimLost:
        _LOGGER.info("indexing_claim_lost", extra=details)
    except (IngestionError, EmbeddingError) as exc:
        fail_claim(factory, claim, str(exc))
        _LOGGER.warning("indexing_failed", extra={**details, "error_type": type(exc).__name__})
    except Exception as exc:
        # Provider URLs, source snippets and credentials can appear in exception text.
        fail_claim(factory, claim, "Indexing failed unexpectedly. Check the worker logs.")
        _LOGGER.error("indexing_failed", extra={**details, "error_type": type(exc).__name__})
    else:
        details = {**details, **stats, "latency_ms": round((perf_counter() - started) * 1000)}
        _LOGGER.info("indexing_completed", extra=details)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Process repository indexing jobs")
    parser.add_argument("--once", action="store_true", help="Process at most one available indexing job")
    arguments = parser.parse_args()
    configure_logging()
    init_db()
    if arguments.once:
        process_one()
        return

    stopping = Event()

    def stop(_signum: int, _frame: object) -> None:
        stopping.set()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    while not stopping.is_set():
        try:
            if not process_one():
                stopping.wait(0.75)
        except SQLAlchemyError as exc:
            _LOGGER.error("indexing_queue_unavailable", extra={"error_type": type(exc).__name__})
            stopping.wait(2)


if __name__ == "__main__":
    main()
