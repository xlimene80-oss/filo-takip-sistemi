import os
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL")

if DATABASE_URL:
    if DATABASE_URL.startswith("postgres://"):
        DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
    elif DATABASE_URL.startswith("postgresql://"):
        DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)
    SQLALCHEMY_DATABASE_URL = DATABASE_URL
    engine = create_engine(
        SQLALCHEMY_DATABASE_URL,
        pool_pre_ping=True,
    )
else:
    SQLALCHEMY_DATABASE_URL = "sqlite:///./fleet.db"
    engine = create_engine(
        SQLALCHEMY_DATABASE_URL,
        connect_args={"check_same_thread": False},
    )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def run_safe_migrations():
    """Safely adds new columns to existing SQLite or PostgreSQL tables without data loss."""
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    is_postgres = engine.dialect.name == "postgresql"

    bool_true = "TRUE" if is_postgres else "1"
    migrations = {
        "users": [
            ("email", "VARCHAR(255)"),
            ("full_name", "VARCHAR(120) DEFAULT 'Kullanıcı'"),
            ("is_active", f"BOOLEAN DEFAULT {bool_true}"),
        ],
        "vehicles": [
            ("speed_limit", "FLOAT DEFAULT 110.0"),
            ("inspection_date", "DATE"),
            ("insurance_date", "DATE"),
            ("next_maintenance_km", "INTEGER"),
        ],
    }

    with engine.begin() as conn:
        for table_name, columns in migrations.items():
            if table_name not in existing_tables:
                continue
            current_cols = {c["name"] for c in inspector.get_columns(table_name)}
            for col_name, col_ddl in columns:
                if col_name not in current_cols:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}"))

        # Ensure existing vehicles have a default speed_limit if NULL
        if "vehicles" in existing_tables:
            conn.execute(text("UPDATE vehicles SET speed_limit = 110.0 WHERE speed_limit IS NULL"))
        if "users" in existing_tables:
            conn.execute(text(f"UPDATE users SET is_active = {bool_true} WHERE is_active IS NULL"))


def init_db():
    Base.metadata.create_all(bind=engine)
    run_safe_migrations()
