from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Optional

from sqlalchemy import DateTime, create_engine, event, inspect
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.types import TypeDecorator


def _int_env(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        return default


# Configurable connection pool & statement timeout settings
DB_POOL_SIZE = _int_env("DB_POOL_SIZE", 5, minimum=1)
DB_MAX_OVERFLOW = _int_env("DB_MAX_OVERFLOW", 10, minimum=0)
DB_POOL_TIMEOUT = _int_env("DB_POOL_TIMEOUT", 30, minimum=1)
DB_POOL_RECYCLE = _int_env("DB_POOL_RECYCLE", 1800, minimum=30)
DB_STATEMENT_TIMEOUT_MS = _int_env("DB_STATEMENT_TIMEOUT_MS", 15000, minimum=500)


def get_db_pool_config() -> dict:
    return {
        "pool_size": DB_POOL_SIZE,
        "max_overflow": DB_MAX_OVERFLOW,
        "pool_timeout": DB_POOL_TIMEOUT,
        "pool_recycle": DB_POOL_RECYCLE,
        "statement_timeout_ms": DB_STATEMENT_TIMEOUT_MS,
    }


def resolve_database_url() -> str:
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        if database_url.startswith("postgres://"):
            return database_url.replace("postgres://", "postgresql+psycopg://", 1)
        if database_url.startswith("postgresql://"):
            return database_url.replace("postgresql://", "postgresql+psycopg://", 1)
        return database_url
    return "sqlite:///./fleet.db"


DATABASE_URL = os.getenv("DATABASE_URL")
SQLALCHEMY_DATABASE_URL = resolve_database_url()

if SQLALCHEMY_DATABASE_URL.startswith("sqlite"):
    engine = create_engine(
        SQLALCHEMY_DATABASE_URL,
        connect_args={
            "check_same_thread": False,
            "timeout": DB_STATEMENT_TIMEOUT_MS / 1000.0,
        },
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite_connection(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute(f"PRAGMA busy_timeout={DB_STATEMENT_TIMEOUT_MS}")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()
else:
    engine = create_engine(
        SQLALCHEMY_DATABASE_URL,
        pool_pre_ping=True,
        pool_size=DB_POOL_SIZE,
        max_overflow=DB_MAX_OVERFLOW,
        pool_timeout=DB_POOL_TIMEOUT,
        pool_recycle=DB_POOL_RECYCLE,
        connect_args={
            "options": f"-c statement_timeout={DB_STATEMENT_TIMEOUT_MS}",
        },
    )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def utcnow() -> datetime:
    """Returns current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Ensures a datetime is timezone-aware UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def to_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    """Formats a datetime as RFC 3339 / ISO 8601 UTC string ending with 'Z'."""
    aware = ensure_utc(dt)
    if aware is None:
        return None
    return aware.isoformat().replace("+00:00", "Z")


class UTCDateTime(TypeDecorator):
    """
    Timezone-aware UTC DateTime column type.
    - PostgreSQL: TIMESTAMPTZ (native UTC aware read/write)
    - SQLite: stores normalized UTC ISO strings compatible with legacy rows and
      always returns timezone-aware UTC datetimes on read.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        aware = ensure_utc(value)
        if dialect.name == "sqlite":
            return aware.replace(tzinfo=None)
        return aware

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return ensure_utc(value)


def run_migrations(target_engine=None) -> None:
    """
    Single schema migration entrypoint backed by Alembic.
    - Empty DB: runs all migrations from baseline to head.
    - Alembic-managed DB (has alembic_version): upgrades to head.
    - Existing pre-Alembic DB (has app tables but no alembic_version): refuses to
      guess/recreate tables and raises an actionable RuntimeError instructing the
      operator to stamp baseline first.
    """
    from alembic import command
    from alembic.config import Config

    active_engine = target_engine or engine
    inspector = inspect(active_engine)
    existing_tables = set(inspector.get_table_names())
    has_alembic = "alembic_version" in existing_tables
    app_tables = existing_tables - {"alembic_version", "sqlite_sequence"}

    if not has_alembic and app_tables:
        raise RuntimeError(
            "Mevcut veritabanında 'alembic_version' tablosu bulunamadı. "
            "Veri kaybını önlemek için önce baseline sürümünü damgalayıp ardından "
            "migration uygulayın:\n"
            "  cd backend && alembic stamp 0001_baseline_schema && alembic upgrade head"
        )

    backend_dir = Path(__file__).resolve().parent
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.attributes["database_url"] = active_engine.url.render_as_string(hide_password=False)
    alembic_cfg.attributes["skip_logging_config"] = True

    command.upgrade(alembic_cfg, "head")


# Single canonical entrypoint (kept as init_db alias for existing scripts/tools)
init_db = run_migrations
