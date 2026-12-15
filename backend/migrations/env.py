from alembic import context
from sqlalchemy import text

from app.core.config import PostgresSettings
from app.database.models import Base
from app.database.postgres import engine_for


def run():
    engine = engine_for(PostgresSettings(), direct=True)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=Base.metadata)
            with context.begin_transaction():
                connection.execute(text("SET LOCAL lock_timeout = '5s'"))
                connection.execute(text("SET LOCAL statement_timeout = '30s'"))
                context.run_migrations()
    finally:
        engine.dispose()


try:
    run()
except Exception as error:
    raise SystemExit(f"Migration failed ({type(error).__name__}). Check direct URL and schema.") from None
