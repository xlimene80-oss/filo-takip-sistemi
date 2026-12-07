"""Phase 5 alert logic schema: per-user alert_reads table, LiveLocation.signal_lost_at,
and configurable signal-lost thresholds on alert_settings and vehicles.

Revision ID: 0004_phase5_alert_logic
Revises: 0003_phase3_ingestion_state
Create Date: 2026-12-06 23:54:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0004_phase5_alert_logic"
down_revision: Union[str, Sequence[str], None] = "0003_phase3_ingestion_state"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _col_names(inspector, table_name: str) -> set[str]:
    return {c["name"] for c in inspector.get_columns(table_name)}


def _index_names(inspector, table_name: str) -> set[str]:
    return {i["name"] for i in inspector.get_indexes(table_name) if i.get("name")}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    # 1. AlertSettings: default signal lost thresholds (5 min active, 60 min ignition off)
    as_cols = _col_names(inspector, "alert_settings")
    if "signal_lost_threshold_minutes" not in as_cols:
        op.add_column(
            "alert_settings",
            sa.Column(
                "signal_lost_threshold_minutes",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("5"),
            ),
        )
    if "signal_lost_ignition_off_minutes" not in as_cols:
        op.add_column(
            "alert_settings",
            sa.Column(
                "signal_lost_ignition_off_minutes",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("60"),
            ),
        )

    # 2. Vehicles: optional per-vehicle signal_lost_threshold_minutes override
    v_cols = _col_names(inspector, "vehicles")
    if "signal_lost_threshold_minutes" not in v_cols:
        op.add_column(
            "vehicles",
            sa.Column("signal_lost_threshold_minutes", sa.Integer(), nullable=True),
        )

    # 3. LiveLocations: signal_lost_at marker for single SIGNAL_LOST & SIGNAL_RESTORED transition
    ll_cols = _col_names(inspector, "live_locations")
    if "signal_lost_at" not in ll_cols:
        op.add_column(
            "live_locations",
            sa.Column("signal_lost_at", sa.DateTime(timezone=True), nullable=True),
        )

    # 4. New table: alert_reads (per-user read tracking)
    if "alert_reads" not in existing_tables:
        op.create_table(
            "alert_reads",
            sa.Column("alert_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["alert_id"],
                ["alerts.id"],
                name="fk_alert_reads_alert_id",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["user_id"],
                ["users.id"],
                name="fk_alert_reads_user_id",
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("alert_id", "user_id", name="pk_alert_reads"),
        )
        op.create_index("ix_alert_reads_user_id", "alert_reads", ["user_id"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "alert_reads" in existing_tables:
        if "ix_alert_reads_user_id" in _index_names(inspector, "alert_reads"):
            op.drop_index("ix_alert_reads_user_id", table_name="alert_reads")
        op.drop_table("alert_reads")

    ll_cols = _col_names(inspector, "live_locations")
    if "signal_lost_at" in ll_cols:
        if dialect == "postgresql":
            op.drop_column("live_locations", "signal_lost_at")
        else:
            with op.batch_alter_table("live_locations") as batch_op:
                batch_op.drop_column("signal_lost_at")

    v_cols = _col_names(inspector, "vehicles")
    if "signal_lost_threshold_minutes" in v_cols:
        if dialect == "postgresql":
            op.drop_column("vehicles", "signal_lost_threshold_minutes")
        else:
            with op.batch_alter_table("vehicles") as batch_op:
                batch_op.drop_column("signal_lost_threshold_minutes")

    as_cols = _col_names(inspector, "alert_settings")
    if dialect == "postgresql":
        if "signal_lost_ignition_off_minutes" in as_cols:
            op.drop_column("alert_settings", "signal_lost_ignition_off_minutes")
        if "signal_lost_threshold_minutes" in as_cols:
            op.drop_column("alert_settings", "signal_lost_threshold_minutes")
    else:
        with op.batch_alter_table("alert_settings") as batch_op:
            if "signal_lost_ignition_off_minutes" in as_cols:
                batch_op.drop_column("signal_lost_ignition_off_minutes")
            if "signal_lost_threshold_minutes" in as_cols:
                batch_op.drop_column("signal_lost_threshold_minutes")
