"""Actor-scoped storage for completed fixture comparisons."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import JSON, DateTime, Index, String, select, update
from sqlalchemy.orm import Mapped, mapped_column

from app.core.errors import DomainError
from app.db.base import Base
from app.model_evaluation.screening import compare_fixture_models
from app.models.screening_benchmark import (
    LiveScreeningPlan,
    LiveScreeningRecord,
    LiveScreeningResult,
    LiveScreeningSummary,
    ManualModelTestMeasurement,
    ManualModelTestSummary,
    ScreeningComparison,
    ScreeningRunSummary,
)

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


class LiveScreeningRunRow(Base):
    __tablename__ = "screening_live_runs"
    actor_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    plan: Mapped[dict] = mapped_column(JSON)
    plan_hash: Mapped[str] = mapped_column(String(64))
    report: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))

    __table_args__ = (Index("ix_screening_live_runs_recent", "actor_id", "started_at", "run_id"),)


def _utc(timestamp: datetime) -> datetime:
    return timestamp.astimezone(UTC) if timestamp.tzinfo else timestamp.replace(tzinfo=UTC)


class LiveScreeningHistory:
    def __init__(self, sessions, authorize):
        self.sessions = sessions
        self.authorize = authorize

    def start(self, session, actor, plan, plan_hash, started_at, deadline):
        # Joined to the transaction that spends the single-use approval.
        session.add(
            LiveScreeningRunRow(
                actor_id=actor.actor_id,
                run_id=str(plan.run_id),
                started_at=started_at,
                deadline=deadline,
                plan=plan.model_dump(mode="json"),
                plan_hash=plan_hash,
            )
        )

    def checkpoint(self, actor, run_id, report):
        self._write_report(actor, run_id, report, finished=False)

    def finish(self, actor, run_id, report=None):
        self._write_report(actor, run_id, report, finished=True)

    def _write_report(self, actor, run_id, report, *, finished):
        updates = {}
        if report is not None:
            updates["report"] = report.model_dump(
                mode="json", exclude={"plan", "plan_hash", "started_at"}
            )
        if finished:
            updates["finished_at"] = datetime.now(UTC)
        with self.sessions.begin() as session:
            completed = session.execute(
                update(LiveScreeningRunRow)
                .where(
                    LiveScreeningRunRow.actor_id == actor.actor_id,
                    LiveScreeningRunRow.run_id == str(run_id),
                    LiveScreeningRunRow.finished_at.is_(None),
                )
                .values(**updates)
            )
            if completed.rowcount != 1:
                raise RuntimeError(
                    "Live screening history cannot update an unknown or terminal run."
                )

    def _project(self, row, now):
        plan = LiveScreeningPlan.model_validate(row.plan)
        started_at = _utc(row.started_at)
        finished_at = _utc(row.finished_at) if row.finished_at else None
        report = None
        quality = None
        if row.report is not None:
            report = LiveScreeningResult.model_validate(
                {
                    **row.report,
                    "plan": plan,
                    "plan_hash": row.plan_hash,
                    "started_at": started_at,
                }
            )
        if finished_at or now >= _utc(row.deadline):
            if report is None:
                status = "interrupted"
            else:
                quality = report.result.quality_percent
                status = "completed" if quality is not None else "partial"
        else:
            status = "running"
        return LiveScreeningRecord(
            summary=LiveScreeningSummary(
                run_id=plan.run_id,
                provider_name=plan.provider_name,
                integration=plan.integration,
                model=plan.model,
                dataset_version=plan.dataset_version,
                scoring_version=plan.scoring_version,
                started_at=started_at,
                finished_at=finished_at,
                status=status,
                quality_percent=quality,
            ),
            report=report,
        )

    def recent(self, actor):
        with self.sessions() as session:
            self.authorize(actor, session)
            rows = session.scalars(
                select(LiveScreeningRunRow)
                .where(LiveScreeningRunRow.actor_id == actor.actor_id)
                .order_by(LiveScreeningRunRow.started_at.desc(), LiveScreeningRunRow.run_id.desc())
                .limit(HISTORY_LIMIT)
            )
            now = datetime.now(UTC)
            return [self._project(row, now).summary for row in rows]

    def get(self, actor, run_id: UUID):
        with self.sessions() as session:
            self.authorize(actor, session)
            row = session.get(LiveScreeningRunRow, (actor.actor_id, str(run_id)))
            if row is None:
                raise DomainError(
                    "LIVE_SCREENING_RUN_NOT_FOUND", "Live benchmark run was not found.", 404
                )
            return self._project(row, datetime.now(UTC))


class ManualModelTestRunRow(Base):
    __tablename__ = "manual_model_test_runs"
    actor_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    provider_name: Mapped[str] = mapped_column(String(200))
    integration: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(200))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    measurement: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    __table_args__ = (
        Index("ix_manual_model_test_runs_recent", "actor_id", "started_at", "run_id"),
    )


class ManualModelTestHistory:
    def __init__(self, sessions, authorize):
        self.sessions = sessions
        self.authorize = authorize

    def start(self, session, actor, plan, started_at):
        # This transaction also consumes the exact, single-use approval.
        session.add(
            ManualModelTestRunRow(
                actor_id=actor.actor_id,
                run_id=str(plan.run_id),
                provider_name=plan.provider_name,
                integration=plan.integration,
                model=plan.model,
                started_at=started_at,
                deadline=plan.expires_at + timedelta(seconds=plan.timeout_seconds_per_request),
            )
        )

    def finish(self, actor, run_id, result=None):
        measurement = (
            result.model_dump(mode="json", exclude={"provider_name", "model", "response"})
            if result is not None
            else None
        )
        with self.sessions.begin() as session:
            updated = session.execute(
                update(ManualModelTestRunRow)
                .where(
                    ManualModelTestRunRow.actor_id == actor.actor_id,
                    ManualModelTestRunRow.run_id == str(run_id),
                    ManualModelTestRunRow.finished_at.is_(None),
                )
                .values(finished_at=datetime.now(UTC), measurement=measurement)
            )
            if updated.rowcount != 1:
                raise RuntimeError(
                    "Manual model test history cannot finish an unknown or terminal run."
                )

    def recent(self, actor):
        with self.sessions() as session:
            self.authorize(actor, session)
            rows = session.scalars(
                select(ManualModelTestRunRow)
                .where(ManualModelTestRunRow.actor_id == actor.actor_id)
                .order_by(
                    ManualModelTestRunRow.started_at.desc(), ManualModelTestRunRow.run_id.desc()
                )
                .limit(HISTORY_LIMIT)
            )
            now = datetime.now(UTC)
            return [self._summary(row, now) for row in rows]

    @staticmethod
    def _summary(row, now):
        measurement = None
        if row.measurement is not None:
            measurement = ManualModelTestMeasurement.model_validate(row.measurement)
            status = "failed" if measurement.error_category else "completed"
        else:
            status = "interrupted" if row.finished_at or now >= _utc(row.deadline) else "running"
        return ManualModelTestSummary(
            run_id=row.run_id,
            provider_name=row.provider_name,
            integration=row.integration,
            model=row.model,
            started_at=_utc(row.started_at),
            finished_at=_utc(row.finished_at) if row.finished_at else None,
            status=status,
            measurement=measurement,
        )
