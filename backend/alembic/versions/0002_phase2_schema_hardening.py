"""Phase 2 schema hardening: BigInteger history id, composite indexes & uniqueness,
UTC TIMESTAMPTZ, live location device/server timestamps, vehicle_geofence_state,
alert geofence_id & composite index, CHECK constraints, and vehicle soft delete.

Revision ID: 0002_phase2_schema_hardening
Revises: 0001_baseline_schema
Create Date: 2026-12-06 22:55:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0002_phase2_schema_hardening"
down_revision: Union[str, Sequence[str], None] = "0001_baseline_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NAMING_CONVENTION = {
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
}


def _col_names(inspector, table_name: str) -> set[str]:
    return {c["name"] for c in inspector.get_columns(table_name)}


def _index_names(inspector, table_name: str) -> set[str]:
    return {idx["name"] for idx in inspector.get_indexes(table_name) if idx.get("name")}


def _unique_names(inspector, table_name: str) -> set[str]:
    return {uq["name"] for uq in inspector.get_unique_constraints(table_name) if uq.get("name")}


def _pg_alter_to_timestamptz(table_name: str, column_name: str) -> None:
    op.execute(
        sa.text(
            f"ALTER TABLE {table_name} "
            f"ALTER COLUMN {column_name} TYPE TIMESTAMPTZ "
            f"USING {column_name} AT TIME ZONE 'UTC'"
        )
    )


def _pg_alter_to_naive_timestamp(table_name: str, column_name: str) -> None:
    op.execute(
        sa.text(
            f"ALTER TABLE {table_name} "
            f"ALTER COLUMN {column_name} TYPE TIMESTAMP WITHOUT TIME ZONE "
            f"USING {column_name} AT TIME ZONE 'UTC'"
        )
    )


def _ensure_no_nulls(bind, table_name: str, column_name: str) -> None:
    null_count = bind.execute(
        sa.text(f"SELECT COUNT(*) FROM {table_name} WHERE {column_name} IS NULL")
    ).scalar()
    if null_count:
        raise RuntimeError(
            f"{table_name}.{column_name} alanında {null_count} adet NULL kayıt var; "
            f"veri kaybı olmaması için migration durduruldu."
        )


def _ensure_no_history_duplicates(bind) -> None:
    dup_groups = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM ("
            "  SELECT vehicle_id, recorded_at FROM history_routes "
            "  GROUP BY vehicle_id, recorded_at HAVING COUNT(*) > 1"
            ") AS dup_check"
        )
    ).scalar()
    if dup_groups:
        raise RuntimeError(
            f"history_routes tablosunda {dup_groups} adet mükerrer (vehicle_id, recorded_at) grubu "
            f"bulundu. Benzersizlik kısıtı eklenmeden önce mükerrer kayıtları güvenli şekilde temizleyin."
        )


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    inspector = sa.inspect(bind)

    # Pre-flight non-destructive data integrity guards
    _ensure_no_nulls(bind, "live_locations", "vehicle_id")
    _ensure_no_nulls(bind, "history_routes", "vehicle_id")
    _ensure_no_nulls(bind, "history_routes", "recorded_at")
    _ensure_no_history_duplicates(bind)

    # 1. Vehicles: add deleted_at (soft delete) + index; TIMESTAMPTZ on PostgreSQL
    vehicle_cols = _col_names(inspector, "vehicles")
    if "deleted_at" not in vehicle_cols:
        op.add_column("vehicles", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    if "ix_vehicles_deleted_at" not in _index_names(inspector, "vehicles"):
        op.create_index("ix_vehicles_deleted_at", "vehicles", ["deleted_at"], unique=False)
    if dialect == "postgresql":
        _pg_alter_to_timestamptz("vehicles", "created_at")

    # 2. Remaining timestamp columns -> TIMESTAMPTZ on PostgreSQL
    if dialect == "postgresql":
        _pg_alter_to_timestamptz("users", "created_at")
        _pg_alter_to_timestamptz("geofences", "created_at")
        _pg_alter_to_timestamptz("alert_settings", "updated_at")
        _pg_alter_to_timestamptz("alerts", "created_at")
        _pg_alter_to_timestamptz("driving_events", "created_at")
        _pg_alter_to_timestamptz("live_locations", "last_updated")
        _pg_alter_to_timestamptz("history_routes", "recorded_at")

    # 3. LiveLocation: device_time, last_seen_at, ignition_changed_at, NOT NULL vehicle_id, CHECKs
    ll_cols = _col_names(inspector, "live_locations")
    ll_fks = inspector.get_foreign_keys("live_locations")

    if dialect == "postgresql":
        if "is_mock" not in ll_cols:
            op.add_column("live_locations", sa.Column("is_mock", sa.Boolean(), nullable=True, server_default=sa.false()))
        if "accuracy" not in ll_cols:
            op.add_column("live_locations", sa.Column("accuracy", sa.Float(), nullable=True))
        if "device_time" not in ll_cols:
            op.add_column("live_locations", sa.Column("device_time", sa.DateTime(timezone=True), nullable=True))
        if "last_seen_at" not in ll_cols:
            op.add_column("live_locations", sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True))
        if "ignition_changed_at" not in ll_cols:
            op.add_column("live_locations", sa.Column("ignition_changed_at", sa.DateTime(timezone=True), nullable=True))
        op.alter_column("live_locations", "vehicle_id", existing_type=sa.Integer(), nullable=False)
        op.create_check_constraint(
            "ck_live_locations_latitude_range",
            "live_locations",
            "latitude IS NULL OR (latitude >= -90 AND latitude <= 90)",
        )
        op.create_check_constraint(
            "ck_live_locations_longitude_range",
            "live_locations",
            "longitude IS NULL OR (longitude >= -180 AND longitude <= 180)",
        )
        op.create_check_constraint(
            "ck_live_locations_speed_non_negative",
            "live_locations",
            "speed IS NULL OR speed >= 0",
        )
    else:
        with op.batch_alter_table(
            "live_locations",
            recreate="always",
            naming_convention=NAMING_CONVENTION,
        ) as batch_op:
            if "is_mock" not in ll_cols:
                batch_op.add_column(sa.Column("is_mock", sa.Boolean(), nullable=True, server_default=sa.false()))
            if "accuracy" not in ll_cols:
                batch_op.add_column(sa.Column("accuracy", sa.Float(), nullable=True))
            if "device_time" not in ll_cols:
                batch_op.add_column(sa.Column("device_time", sa.DateTime(timezone=True), nullable=True))
            if "last_seen_at" not in ll_cols:
                batch_op.add_column(sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True))
            if "ignition_changed_at" not in ll_cols:
                batch_op.add_column(sa.Column("ignition_changed_at", sa.DateTime(timezone=True), nullable=True))
            batch_op.alter_column("vehicle_id", existing_type=sa.Integer(), nullable=False)
            # Ensure ON DELETE CASCADE on legacy SQLite FK
            for fk in ll_fks:
                if fk.get("constrained_columns") == ["vehicle_id"] and (fk.get("options") or {}).get("ondelete") != "CASCADE":
                    fk_name = fk.get("name") or "fk_live_locations_vehicle_id_vehicles"
                    batch_op.drop_constraint(fk_name, type_="foreignkey")
                    batch_op.create_foreign_key(
                        "fk_live_locations_vehicle_id_vehicles",
                        "vehicles",
                        ["vehicle_id"],
                        ["id"],
                        ondelete="CASCADE",
                    )
            batch_op.create_check_constraint(
                "ck_live_locations_latitude_range",
                "latitude IS NULL OR (latitude >= -90 AND latitude <= 90)",
            )
            batch_op.create_check_constraint(
                "ck_live_locations_longitude_range",
                "longitude IS NULL OR (longitude >= -180 AND longitude <= 180)",
            )
            batch_op.create_check_constraint(
                "ck_live_locations_speed_non_negative",
                "speed IS NULL OR speed >= 0",
            )

    # 4. HistoryRoute: BigInteger id, extra telemetry columns, composite unique (vehicle_id, recorded_at),
    #    drop redundant single-column vehicle_id index (kept recorded_at index for fleet-wide date range reports),
    #    CHECK constraints, and ON DELETE CASCADE FK.
    hr_cols = _col_names(inspector, "history_routes")
    hr_indexes = _index_names(inspector, "history_routes")
    hr_uniques = _unique_names(inspector, "history_routes")
    hr_fks = inspector.get_foreign_keys("history_routes")

    if dialect == "postgresql":
        op.alter_column(
            "history_routes",
            "id",
            existing_type=sa.Integer(),
            type_=sa.BigInteger(),
            existing_nullable=False,
        )
        op.execute(sa.text("ALTER SEQUENCE IF EXISTS history_routes_id_seq AS BIGINT"))

        if "heading" not in hr_cols:
            op.add_column("history_routes", sa.Column("heading", sa.Float(), nullable=True))
        if "accuracy" not in hr_cols:
            op.add_column("history_routes", sa.Column("accuracy", sa.Float(), nullable=True))
        if "ignition" not in hr_cols:
            op.add_column("history_routes", sa.Column("ignition", sa.Boolean(), nullable=True))
        if "is_mock" not in hr_cols:
            op.add_column("history_routes", sa.Column("is_mock", sa.Boolean(), nullable=True, server_default=sa.false()))
        if "received_at" not in hr_cols:
            op.add_column("history_routes", sa.Column("received_at", sa.DateTime(timezone=True), nullable=True))

        op.alter_column("history_routes", "vehicle_id", existing_type=sa.Integer(), nullable=False)
        op.alter_column("history_routes", "recorded_at", existing_type=sa.DateTime(timezone=True), nullable=False)

        # Support zero-downtime pre-created CONCURRENTLY unique index if operator created it beforehand
        if "uq_history_routes_vehicle_recorded_at" not in hr_uniques:
            if "uq_history_routes_vehicle_recorded_at" in hr_indexes:
                op.execute(
                    sa.text(
                        "ALTER TABLE history_routes "
                        "ADD CONSTRAINT uq_history_routes_vehicle_recorded_at "
                        "UNIQUE USING INDEX uq_history_routes_vehicle_recorded_at"
                    )
                )
            else:
                op.create_unique_constraint(
                    "uq_history_routes_vehicle_recorded_at",
                    "history_routes",
                    ["vehicle_id", "recorded_at"],
                )

        if "ix_history_routes_vehicle_id" in hr_indexes:
            op.drop_index("ix_history_routes_vehicle_id", table_name="history_routes")
        if "ix_history_routes_recorded_at" not in hr_indexes:
            op.create_index("ix_history_routes_recorded_at", "history_routes", ["recorded_at"], unique=False)

        op.create_check_constraint(
            "ck_history_routes_latitude_range",
            "history_routes",
            "latitude IS NULL OR (latitude >= -90 AND latitude <= 90)",
        )
        op.create_check_constraint(
            "ck_history_routes_longitude_range",
            "history_routes",
            "longitude IS NULL OR (longitude >= -180 AND longitude <= 180)",
        )
        op.create_check_constraint(
            "ck_history_routes_speed_non_negative",
            "history_routes",
            "speed IS NULL OR speed >= 0",
        )
    else:
        with op.batch_alter_table(
            "history_routes",
            recreate="always",
            naming_convention=NAMING_CONVENTION,
        ) as batch_op:
            if "heading" not in hr_cols:
                batch_op.add_column(sa.Column("heading", sa.Float(), nullable=True))
            if "accuracy" not in hr_cols:
                batch_op.add_column(sa.Column("accuracy", sa.Float(), nullable=True))
            if "ignition" not in hr_cols:
                batch_op.add_column(sa.Column("ignition", sa.Boolean(), nullable=True))
            if "is_mock" not in hr_cols:
                batch_op.add_column(sa.Column("is_mock", sa.Boolean(), nullable=True, server_default=sa.false()))
            if "received_at" not in hr_cols:
                batch_op.add_column(sa.Column("received_at", sa.DateTime(timezone=True), nullable=True))

            batch_op.alter_column("vehicle_id", existing_type=sa.Integer(), nullable=False)
            batch_op.alter_column("recorded_at", existing_type=sa.DateTime(timezone=True), nullable=False)

            for fk in hr_fks:
                if fk.get("constrained_columns") == ["vehicle_id"] and (fk.get("options") or {}).get("ondelete") != "CASCADE":
                    fk_name = fk.get("name") or "fk_history_routes_vehicle_id_vehicles"
                    batch_op.drop_constraint(fk_name, type_="foreignkey")
                    batch_op.create_foreign_key(
                        "fk_history_routes_vehicle_id_vehicles",
                        "vehicles",
                        ["vehicle_id"],
                        ["id"],
                        ondelete="CASCADE",
                    )

            if "uq_history_routes_vehicle_recorded_at" not in hr_uniques:
                batch_op.create_unique_constraint(
                    "uq_history_routes_vehicle_recorded_at",
                    ["vehicle_id", "recorded_at"],
                )
            if "ix_history_routes_vehicle_id" in hr_indexes:
                batch_op.drop_index("ix_history_routes_vehicle_id")
            if "ix_history_routes_recorded_at" not in hr_indexes:
                batch_op.create_index("ix_history_routes_recorded_at", ["recorded_at"], unique=False)

            batch_op.create_check_constraint(
                "ck_history_routes_latitude_range",
                "latitude IS NULL OR (latitude >= -90 AND latitude <= 90)",
            )
            batch_op.create_check_constraint(
                "ck_history_routes_longitude_range",
                "longitude IS NULL OR (longitude >= -180 AND longitude <= 180)",
            )
            batch_op.create_check_constraint(
                "ck_history_routes_speed_non_negative",
                "speed IS NULL OR speed >= 0",
            )

    # 5. New table: vehicle_geofence_state (composite PK, ON DELETE CASCADE)
    existing_tables = set(inspector.get_table_names())
    if "vehicle_geofence_state" not in existing_tables:
        op.create_table(
            "vehicle_geofence_state",
            sa.Column("vehicle_id", sa.Integer(), nullable=False),
            sa.Column("geofence_id", sa.Integer(), nullable=False),
            sa.Column("is_inside", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["vehicle_id"],
                ["vehicles.id"],
                name="fk_vehicle_geofence_state_vehicle_id",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["geofence_id"],
                ["geofences.id"],
                name="fk_vehicle_geofence_state_geofence_id",
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("vehicle_id", "geofence_id", name="pk_vehicle_geofence_state"),
        )
        op.create_index(
            "ix_vehicle_geofence_state_geofence_id",
            "vehicle_geofence_state",
            ["geofence_id"],
            unique=False,
        )

    # 6. Alert: geofence_id (nullable FK SET NULL) + composite index (vehicle_id, alert_type, created_at)
    alert_cols = _col_names(inspector, "alerts")
    alert_indexes = _index_names(inspector, "alerts")

    if dialect == "postgresql":
        if "geofence_id" not in alert_cols:
            op.add_column("alerts", sa.Column("geofence_id", sa.Integer(), nullable=True))
            op.create_foreign_key(
                "fk_alerts_geofence_id",
                "alerts",
                "geofences",
                ["geofence_id"],
                ["id"],
                ondelete="SET NULL",
            )
        if "ix_alerts_vehicle_type_created_at" not in alert_indexes:
            op.create_index(
                "ix_alerts_vehicle_type_created_at",
                "alerts",
                ["vehicle_id", "alert_type", "created_at"],
                unique=False,
            )
    else:
        with op.batch_alter_table(
            "alerts",
            recreate="always",
            naming_convention=NAMING_CONVENTION,
        ) as batch_op:
            if "geofence_id" not in alert_cols:
                batch_op.add_column(sa.Column("geofence_id", sa.Integer(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_alerts_geofence_id",
                    "geofences",
                    ["geofence_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if "ix_alerts_vehicle_type_created_at" not in alert_indexes:
                batch_op.create_index(
                    "ix_alerts_vehicle_type_created_at",
                    ["vehicle_id", "alert_type", "created_at"],
                    unique=False,
                )

    # 7. DrivingEvent: coordinate & speed CHECK constraints
    if dialect == "postgresql":
        op.create_check_constraint(
            "ck_driving_events_lat_range",
            "driving_events",
            "lat IS NULL OR (lat >= -90 AND lat <= 90)",
        )
        op.create_check_constraint(
            "ck_driving_events_lng_range",
            "driving_events",
            "lng IS NULL OR (lng >= -180 AND lng <= 180)",
        )
        op.create_check_constraint(
            "ck_driving_events_speed_non_negative",
            "driving_events",
            "speed_kmh IS NULL OR speed_kmh >= 0",
        )
    else:
        with op.batch_alter_table(
            "driving_events",
            recreate="always",
            naming_convention=NAMING_CONVENTION,
        ) as batch_op:
            batch_op.create_check_constraint(
                "ck_driving_events_lat_range",
                "lat IS NULL OR (lat >= -90 AND lat <= 90)",
            )
            batch_op.create_check_constraint(
                "ck_driving_events_lng_range",
                "lng IS NULL OR (lng >= -180 AND lng <= 180)",
            )
            batch_op.create_check_constraint(
                "ck_driving_events_speed_non_negative",
                "speed_kmh IS NULL OR speed_kmh >= 0",
            )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    inspector = sa.inspect(bind)

    # 7. DrivingEvent: drop CHECK constraints
    if dialect == "postgresql":
        op.drop_constraint("ck_driving_events_speed_non_negative", "driving_events", type_="check")
        op.drop_constraint("ck_driving_events_lng_range", "driving_events", type_="check")
        op.drop_constraint("ck_driving_events_lat_range", "driving_events", type_="check")
    else:
        with op.batch_alter_table(
            "driving_events",
            recreate="always",
            naming_convention=NAMING_CONVENTION,
        ) as batch_op:
            batch_op.drop_constraint("ck_driving_events_speed_non_negative", type_="check")
            batch_op.drop_constraint("ck_driving_events_lng_range", type_="check")
            batch_op.drop_constraint("ck_driving_events_lat_range", type_="check")

    # 6. Alert: drop composite index & geofence_id
    alert_indexes = _index_names(inspector, "alerts")
    alert_cols = _col_names(inspector, "alerts")
    if dialect == "postgresql":
        if "ix_alerts_vehicle_type_created_at" in alert_indexes:
            op.drop_index("ix_alerts_vehicle_type_created_at", table_name="alerts")
        if "geofence_id" in alert_cols:
            op.drop_constraint("fk_alerts_geofence_id", "alerts", type_="foreignkey")
            op.drop_column("alerts", "geofence_id")
    else:
        with op.batch_alter_table(
            "alerts",
            recreate="always",
            naming_convention=NAMING_CONVENTION,
        ) as batch_op:
            if "ix_alerts_vehicle_type_created_at" in alert_indexes:
                batch_op.drop_index("ix_alerts_vehicle_type_created_at")
            if "geofence_id" in alert_cols:
                batch_op.drop_constraint("fk_alerts_geofence_id", type_="foreignkey")
                batch_op.drop_column("geofence_id")

    # 5. Drop vehicle_geofence_state
    if "vehicle_geofence_state" in set(inspector.get_table_names()):
        if "ix_vehicle_geofence_state_geofence_id" in _index_names(inspector, "vehicle_geofence_state"):
            op.drop_index("ix_vehicle_geofence_state_geofence_id", table_name="vehicle_geofence_state")
        op.drop_table("vehicle_geofence_state")

    # 4. HistoryRoute: revert constraints, columns, index, and BigInteger
    hr_cols = _col_names(inspector, "history_routes")
    hr_indexes = _index_names(inspector, "history_routes")
    hr_uniques = _unique_names(inspector, "history_routes")
    if dialect == "postgresql":
        op.drop_constraint("ck_history_routes_speed_non_negative", "history_routes", type_="check")
        op.drop_constraint("ck_history_routes_longitude_range", "history_routes", type_="check")
        op.drop_constraint("ck_history_routes_latitude_range", "history_routes", type_="check")
        if "uq_history_routes_vehicle_recorded_at" in hr_uniques:
            op.drop_constraint("uq_history_routes_vehicle_recorded_at", "history_routes", type_="unique")
        if "ix_history_routes_vehicle_id" not in hr_indexes:
            op.create_index("ix_history_routes_vehicle_id", "history_routes", ["vehicle_id"], unique=False)
        op.alter_column("history_routes", "recorded_at", existing_type=sa.DateTime(timezone=True), nullable=True)
        op.alter_column("history_routes", "vehicle_id", existing_type=sa.Integer(), nullable=True)
        for col in ("received_at", "is_mock", "ignition", "accuracy", "heading"):
            if col in hr_cols:
                op.drop_column("history_routes", col)
        op.execute(sa.text("ALTER SEQUENCE IF EXISTS history_routes_id_seq AS INTEGER"))
        op.alter_column(
            "history_routes",
            "id",
            existing_type=sa.BigInteger(),
            type_=sa.Integer(),
            existing_nullable=False,
        )
    else:
        with op.batch_alter_table(
            "history_routes",
            recreate="always",
            naming_convention=NAMING_CONVENTION,
        ) as batch_op:
            batch_op.drop_constraint("ck_history_routes_speed_non_negative", type_="check")
            batch_op.drop_constraint("ck_history_routes_longitude_range", type_="check")
            batch_op.drop_constraint("ck_history_routes_latitude_range", type_="check")
            if "uq_history_routes_vehicle_recorded_at" in hr_uniques:
                batch_op.drop_constraint("uq_history_routes_vehicle_recorded_at", type_="unique")
            if "ix_history_routes_vehicle_id" not in hr_indexes:
                batch_op.create_index("ix_history_routes_vehicle_id", ["vehicle_id"], unique=False)
            batch_op.alter_column("recorded_at", existing_type=sa.DateTime(timezone=True), nullable=True)
            batch_op.alter_column("vehicle_id", existing_type=sa.Integer(), nullable=True)
            for col in ("received_at", "is_mock", "ignition", "accuracy", "heading"):
                if col in hr_cols:
                    batch_op.drop_column(col)

    # 3. LiveLocation: revert CHECKs, nullability, and new columns
    ll_cols = _col_names(inspector, "live_locations")
    if dialect == "postgresql":
        op.drop_constraint("ck_live_locations_speed_non_negative", "live_locations", type_="check")
        op.drop_constraint("ck_live_locations_longitude_range", "live_locations", type_="check")
        op.drop_constraint("ck_live_locations_latitude_range", "live_locations", type_="check")
        op.alter_column("live_locations", "vehicle_id", existing_type=sa.Integer(), nullable=True)
        for col in ("ignition_changed_at", "last_seen_at", "device_time"):
            if col in ll_cols:
                op.drop_column("live_locations", col)
    else:
        with op.batch_alter_table(
            "live_locations",
            recreate="always",
            naming_convention=NAMING_CONVENTION,
        ) as batch_op:
            batch_op.drop_constraint("ck_live_locations_speed_non_negative", type_="check")
            batch_op.drop_constraint("ck_live_locations_longitude_range", type_="check")
            batch_op.drop_constraint("ck_live_locations_latitude_range", type_="check")
            batch_op.alter_column("vehicle_id", existing_type=sa.Integer(), nullable=True)
            for col in ("ignition_changed_at", "last_seen_at", "device_time"):
                if col in ll_cols:
                    batch_op.drop_column(col)

    # 2. Revert TIMESTAMPTZ -> naive TIMESTAMP on PostgreSQL
    if dialect == "postgresql":
        _pg_alter_to_naive_timestamp("history_routes", "recorded_at")
        _pg_alter_to_naive_timestamp("live_locations", "last_updated")
        _pg_alter_to_naive_timestamp("driving_events", "created_at")
        _pg_alter_to_naive_timestamp("alerts", "created_at")
        _pg_alter_to_naive_timestamp("alert_settings", "updated_at")
        _pg_alter_to_naive_timestamp("geofences", "created_at")
        _pg_alter_to_naive_timestamp("users", "created_at")
        _pg_alter_to_naive_timestamp("vehicles", "created_at")

    # 1. Vehicles: drop deleted_at
    if "ix_vehicles_deleted_at" in _index_names(inspector, "vehicles"):
        op.drop_index("ix_vehicles_deleted_at", table_name="vehicles")
    if "deleted_at" in _col_names(inspector, "vehicles"):
        op.drop_column("vehicles", "deleted_at")
