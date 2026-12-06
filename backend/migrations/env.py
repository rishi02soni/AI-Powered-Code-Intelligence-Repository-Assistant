from alembic import context

from app import models  # noqa: F401
from app.core.config import get_settings
from app.database.base import Base
from app.database.session import build_engine

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=get_settings().db_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = build_engine(get_settings().db_url)
    try:
        with engine.connect() as connection:
            def include_object(_object, name, object_type, _reflected, _compare_to) -> bool:
                postgres_index = object_type == "index" and name in {
                    "ix_embeddings_vector_cosine_hnsw",
                    "ix_code_chunks_search_gin",
                }
                return not postgres_index or connection.dialect.name == "postgresql"

            context.configure(
                connection=connection, target_metadata=target_metadata, include_object=include_object
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
