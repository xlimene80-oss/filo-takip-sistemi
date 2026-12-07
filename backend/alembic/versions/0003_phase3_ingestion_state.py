"""Phase 3 ingestion state columns: persistent IDLE_LONG tracking on live_locations
and 2-packet geofence hysteresis counters on vehicle_geofence_state.

Revision ID: 0003_phase3_ingestion_state
Revises: 0002_phase2_schema_hardening
Create Date: 2026-12-06 23:12:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0003_phase3_ingestion_state"
down_revision: Union[str, Sequence[str], None] = "0002_phase2_schema_hardening"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _col_names(inspector, table_name: str) -> set[str]:
    return {c["name"] for c in inspector.get_columns(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    ll_cols = _col_names(inspector, "live_locations")
    if "idle_started_at" not in ll_cols:
        op.add_column("live_locations", sa.Column("idle_started_at", sa.DateTime(timezone=True), nullable=True))
    if "idle_event_emitted" not in ll_cols:
        op.add_column(
            "live_locations",
            sa.Column("idle_event_emitted", sa.Boolean(), nullable=False, server_default=sa.false()),
        )

    vgs_cols = _col_names(inspector, "vehicle_geofence_state")
    if "pending_inside" not in vgs_cols:
        op.add_column("vehicle_geofence_state", sa.Column("pending_inside", sa.Boolean(), nullable=True))
    if "pending_count" not in vgs_cols:
        op.add_column(
            "vehicle_geofence_state",
            sa.Column("pending_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    inspector = sa.inspect(bind)

    vgs_cols = _col_names(inspector, "vehicle_geofence_state")
    if dialect == "postgresql":
        if "pending_count" in vgs_cols:
            op.drop_column("vehicle_geofence_state", "pending_count")
        if "pending_inside" in vgs_cols:
            op.drop_column("vehicle_geofence_state", "pending_inside")
    else:
        with op.batch_alter_table("vehicle_geofence_state") as batch_op:
            if "pending_count" in vgs_cols:
                batch_op.drop_column("pending_count")
            if "pending_inside" in vgs_cols:
                batch_op.drop_column("pending_inside")

    ll_cols = _col_names(inspector, "live_locations")
    if dialect == "postgresql":
        if "idle_event_emitted" in ll_cols:
            op.drop_column("live_locations", "idle_event_emitted")
        if "idle_started_at" in ll_cols:
            op.drop_column("live_locations", "idle_started_at")
    else:
        with op.batch_alter_table("live_locations") as batch_op:
            if "idle_event_emitted" in ll_cols:
                batch_op.drop_column("idle_event_emitted")
            if "idle_started_at" in ll_cols:
                batch_op.drop_column("idle_started_at")
