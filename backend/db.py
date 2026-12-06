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
    float_type = "DOUBLE PRECISION" if is_postgres else "FLOAT"

    migrations = {
        "users": [
            ("email", "VARCHAR(255)"),
            ("full_name", "VARCHAR(120) DEFAULT 'Kullanıcı'"),
            ("is_active", f"BOOLEAN DEFAULT {bool_true}"),
        ],
        "vehicles": [
            ("speed_limit", f"{float_type} DEFAULT 110.0"),
            ("total_odometer_km", f"{float_type} DEFAULT 0.0"),
            ("next_maintenance_km", f"{float_type} DEFAULT 15000.0"),
            ("fuel_consumption_per_100km", f"{float_type} DEFAULT 8.5"),
            ("inspection_date", "DATE"),
            ("insurance_date", "DATE"),
            ("inspection_expiry_date", "DATE"),
            ("insurance_expiry_date", "DATE"),
        ],
    }

    with engine.begin() as conn:
        for table_name, columns in migrations.items():
            if table_name not in existing_tables:
                continue
            current_cols = {c["name"] for c in inspector.get_columns(table_name)}
            for col_name, col_ddl in columns:
                if is_postgres:
                    conn.execute(
                        text(f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS {col_name} {col_ddl}")
                    )
                elif col_name not in current_cols:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}"))

        if "vehicles" in existing_tables:
            conn.execute(text("UPDATE vehicles SET speed_limit = 110.0 WHERE speed_limit IS NULL"))
            conn.execute(text("UPDATE vehicles SET total_odometer_km = 0.0 WHERE total_odometer_km IS NULL"))
            conn.execute(text("UPDATE vehicles SET fuel_consumption_per_100km = 8.5 WHERE fuel_consumption_per_100km IS NULL"))
            conn.execute(
                text(
                    "UPDATE vehicles SET insurance_expiry_date = insurance_date "
                    "WHERE insurance_expiry_date IS NULL AND insurance_date IS NOT NULL"
                )
            )
            conn.execute(
                text(
                    "UPDATE vehicles SET inspection_expiry_date = inspection_date "
                    "WHERE inspection_expiry_date IS NULL AND inspection_date IS NOT NULL"
                )
            )
            conn.execute(
                text(
                    "UPDATE vehicles SET insurance_date = insurance_expiry_date "
                    "WHERE insurance_date IS NULL AND insurance_expiry_date IS NOT NULL"
                )
            )
            conn.execute(
                text(
                    "UPDATE vehicles SET inspection_date = inspection_expiry_date "
                    "WHERE inspection_date IS NULL AND inspection_expiry_date IS NOT NULL"
                )
            )
        if "users" in existing_tables:
            conn.execute(text(f"UPDATE users SET is_active = {bool_true} WHERE is_active IS NULL"))


def init_db():
    Base.metadata.create_all(bind=engine)
    run_safe_migrations()
