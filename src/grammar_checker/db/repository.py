"""Persistence of anonymous feedback metadata."""

import logging
import uuid

from sqlalchemy.exc import SQLAlchemyError

from grammar_checker.db.database import Database
from grammar_checker.db.models import FeedbackRow
from grammar_checker.logging_setup import log_event_error

logger = logging.getLogger(__name__)


class FeedbackRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def add(
        self,
        *,
        correction_id: str,
        action: str,
        reason: str | None,
        category: str,
        provider: str,
        model: str,
        mode: str,
        dialect: str,
        request_id: str | None,
    ) -> bool:
        """Persist one feedback event. Returns False on storage failure.

        Failure never fails the HTTP request with a 5xx: feedback is a
        courtesy signal, and the caller has nothing at stake (no text is
        attached).
        """
        row = FeedbackRow(
            id=str(uuid.uuid4()),
            correction_id=correction_id,
            action=action,
            reason=reason,
            category=category,
            provider=provider,
            model=model,
            mode=mode,
            dialect=dialect,
            request_id=request_id,
        )
        try:
            async with self._db.session() as session:
                session.add(row)
                await session.commit()
        except SQLAlchemyError as exc:
            log_event_error(logger, "grammar.feedback.persist_failed", exc)
            return False
        return True
