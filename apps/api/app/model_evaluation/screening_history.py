"""Actor-scoped storage for completed fixture comparisons."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import JSON, DateTime, Index, String, select
from sqlalchemy.orm import Mapped, mapped_column

from app.core.errors import DomainError
from app.db.base import Base
from app.model_evaluation.screening import compare_fixture_models
from app.models.screening_benchmark import ScreeningComparison, ScreeningRunSummary

HISTORY_LIMIT = 50


class ScreeningRunRow(Base):
    __tablename__ = "screening_fixture_runs"
    actor_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    comparison: Mapped[dict] = mapped_column(JSON)
    __table_args__ = (
        Index("ix_screening_fixture_runs_recent", "actor_id", "created_at", "run_id"),
    )


class ScreeningHistory:
    def __init__(self, sessions, authorize):
        self.sessions = sessions
        self.authorize = authorize

    async def run(self, actor, config):
        with self.sessions() as session:
            self.authorize(actor, session)
        comparison = await compare_fixture_models(config)
        with self.sessions.begin() as session:
            self.authorize(actor, session)
            session.add(
                ScreeningRunRow(
                    actor_id=actor.actor_id,
                    run_id=str(comparison.run_id),
                    created_at=comparison.created_at,
                    comparison=comparison.model_dump(mode="json"),
                )
            )
        return comparison

    def recent(self, actor):
        with self.sessions() as session:
            self.authorize(actor, session)
            rows = session.scalars(
                select(ScreeningRunRow.comparison)
                .where(ScreeningRunRow.actor_id == actor.actor_id)
                .order_by(ScreeningRunRow.created_at.desc(), ScreeningRunRow.run_id.desc())
                .limit(HISTORY_LIMIT)
            )
            return [
                ScreeningRunSummary(
                    run_id=run.run_id,
                    dataset_version=run.dataset_version,
                    scoring_version=run.scoring_version,
                    created_at=run.created_at,
                    config=run.config,
                    quality_percent={
                        result.model: result.quality_percent for result in run.results
                    },
                )
                for run in (ScreeningComparison.model_validate(payload) for payload in rows)
            ]

    def get(self, actor, run_id: UUID):
        with self.sessions() as session:
            self.authorize(actor, session)
            row = session.get(ScreeningRunRow, (actor.actor_id, str(run_id)))
            if row is None:
                raise DomainError(
                    "SCREENING_RUN_NOT_FOUND", "Fixture comparison was not found.", 404
                )
            return ScreeningComparison.model_validate(row.comparison)
