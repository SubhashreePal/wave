from contextlib import contextmanager

from sqlalchemy import create_engine, make_url, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from ..core.config import PostgresSettings


def connection_url(settings: PostgresSettings, *, direct=False):
    secret = (settings.database_direct_url if direct else None) or settings.database_url
    try:
        url = make_url(secret.get_secret_value())
    except Exception:
        raise ValueError("Invalid PostgreSQL configuration") from None
    if url.drivername not in ("postgres", "postgresql", "postgresql+psycopg") or not url.host:
        raise ValueError("Expected PostgreSQL URL")
    if url.host.endswith(".neon.tech"):
        if url.query.get("sslmode") not in ("require", "verify-ca", "verify-full"):
            raise ValueError("Neon requires TLS")
        if direct and "-pooler." in url.host:
            url = url.set(host=url.host.replace("-pooler.", ".", 1))
    return url.set(drivername="postgresql+psycopg")


def engine_for(settings: PostgresSettings, *, direct=False):
    pool = dict(poolclass=NullPool) if direct else dict(
        pool_size=2, max_overflow=0, pool_timeout=15, pool_recycle=300, pool_pre_ping=True,
    )
    return create_engine(connection_url(settings, direct=direct), **pool, hide_parameters=True,
                         connect_args={"connect_timeout": 8, "prepare_threshold": None,
                                       "tcp_user_timeout": 15000})


@contextmanager
def transaction(engine):
    with Session(engine, expire_on_commit=False) as session, session.begin():
        session.execute(text("SET LOCAL statement_timeout = '10s'"))
        yield session
