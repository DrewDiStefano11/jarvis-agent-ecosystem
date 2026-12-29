from __future__ import annotations

import os
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.conversation import repository as conversation_models  # noqa: F401
from app.db import models  # noqa: F401
from app.db.base import Base
from app.development_agent import baseline_repository as baseline_models  # noqa: F401
from app.development_agent import lineage_repository as lineage_models  # noqa: F401
from app.development_agent import repository as development_models  # noqa: F401
from app.documents import repository as document_models  # noqa: F401
from app.goal_planning import repository as goal_planning_models  # noqa: F401
from app.goals import repository as goal_models  # noqa: F401
from app.model_evaluation import screening_history as screening_models  # noqa: F401
from app.personal_memory import tables as memory_models  # noqa: F401
from app.productivity import repository as reminder_models  # noqa: F401
from app.provider_configuration import groq_repository as groq_capacity_models  # noqa: F401
from app.provider_configuration import repository as provider_configuration_models  # noqa: F401
from app.self_improvement import repository as improvement_models  # noqa: F401
from app.source_edit_planning import repository as source_plan_models  # noqa: F401
from app.source_mutation import repository as source_mutation_models  # noqa: F401

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name, disable_existing_loggers=False)
if database_url := os.getenv("JARVIS_DATABASE_URL"):
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
database_url = config.get_main_option("sqlalchemy.url")
if database_url.startswith("sqlite:///") and ":memory:" not in database_url:
    Path(database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        if connection.dialect.name == "sqlite":
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()
            # Python's legacy SQLite mode does not BEGIN for DDL. Start a real
            # transaction before Alembic so a later retention guard rolls back
            # every earlier downgrade step, including the version table.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
            transactional_ddl=True,
        )
        try:
            with context.begin_transaction():
                context.run_migrations()
            connection.commit()
        except BaseException:
            connection.rollback()
            raise


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
