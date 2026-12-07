"""Phase 6A: Add organizations table and non-destructively link existing users,
vehicles, drivers, geofences, alerts, and alert_settings to a default organization.

Revision ID: 0005_phase6_organizations
Revises: 0004_phase5_alert_logic
Create Date: 2026-12-07 00:08:00.000000

"""
from datetime import datetime, timezone
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0005_phase6_organizations"
down_revision: Union[str, Sequence[str], None] = "0004_phase5_alert_logic"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NAMING_CONVENTION = {
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
}

ORG_TABLES = ("users", "vehicles", "drivers", "geofences", "alerts", "driving_events", "alert_settings")


def _col_names(inspector, table_name: str) -> set[str]:
    return {c["name"] for c in inspector.get_columns(table_name)}


def _index_names(inspector, table_name: str) -> set[str]:
    return {i["name"] for i in inspector.get_indexes(table_name) if i.get("name")}


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    # 1. Create organizations table
    if "organizations" not in existing_tables:
        op.create_table(
            "organizations",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("slug", sa.String(length=80), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_organizations_id", "organizations", ["id"], unique=False)
        op.create_index("ix_organizations_slug", "organizations", ["slug"], unique=True)

    # 2. Seed default organization (id=1) if missing so all existing rows migrate cleanly
    existing_default = bind.execute(
        sa.text("SELECT id FROM organizations WHERE id = 1 OR slug = 'default' LIMIT 1")
    ).fetchone()
    if existing_default is None:
        now_val = datetime.now(timezone.utc) if dialect == "postgresql" else datetime.now(timezone.utc).replace(tzinfo=None)
        bind.execute(
            sa.text(
                "INSERT INTO organizations (id, name, slug, is_active, created_at) "
                "VALUES (:id, :name, :slug, :is_active, :created_at)"
            ),
            {
                "id": 1,
                "name": "Varsayılan Organizasyon",
                "slug": "default",
                "is_active": True,
                "created_at": now_val,
            },
        )
        default_org_id = 1
    else:
        default_org_id = int(existing_default[0])

    if dialect == "postgresql":
        op.execute(
            sa.text(
                "SELECT setval(pg_get_serial_sequence('organizations', 'id'), "
                "GREATEST(1, COALESCE((SELECT MAX(id) FROM organizations), 1)))"
            )
        )

    # 3. Add nullable organization_id, backfill existing data, then enforce NOT NULL + FK + indexes
    for tbl in ORG_TABLES:
        cols = _col_names(inspector, tbl)
        if "organization_id" not in cols:
            op.add_column(tbl, sa.Column("organization_id", sa.Integer(), nullable=True))
        bind.execute(
            sa.text(f"UPDATE {tbl} SET organization_id = :org_id WHERE organization_id IS NULL"),
            {"org_id": default_org_id},
        )

    # Ensure at most one alert_settings row per default org before unique index
    if dialect == "postgresql":
        for tbl in ORG_TABLES:
            ondelete = "CASCADE" if tbl == "alert_settings" else "RESTRICT"
            op.alter_column(tbl, "organization_id", existing_type=sa.Integer(), nullable=False)
            op.create_foreign_key(
                f"fk_{tbl}_organization_id",
                tbl,
                "organizations",
                ["organization_id"],
                ["id"],
                ondelete=ondelete,
            )
            unique_flag = tbl == "alert_settings"
            op.create_index(f"ix_{tbl}_organization_id", tbl, ["organization_id"], unique=unique_flag)

        # Scope vehicle plate uniqueness per organization
        v_indexes = _index_names(inspector, "vehicles")
        if "ix_vehicles_plate" in v_indexes:
            op.drop_index("ix_vehicles_plate", table_name="vehicles")
        op.create_index("ix_vehicles_plate", "vehicles", ["plate"], unique=False)
        op.create_unique_constraint("uq_vehicles_org_plate", "vehicles", ["organization_id", "plate"])
    else:
        for tbl in ORG_TABLES:
            ondelete = "CASCADE" if tbl == "alert_settings" else "RESTRICT"
            unique_flag = tbl == "alert_settings"
            with op.batch_alter_table(
                tbl,
                recreate="always",
                naming_convention=NAMING_CONVENTION,
            ) as batch_op:
                batch_op.alter_column("organization_id", existing_type=sa.Integer(), nullable=False)
                batch_op.create_foreign_key(
                    f"fk_{tbl}_organization_id",
                    "organizations",
                    ["organization_id"],
                    ["id"],
                    ondelete=ondelete,
                )
                batch_op.create_index(f"ix_{tbl}_organization_id", ["organization_id"], unique=unique_flag)
                if tbl == "vehicles":
                    if "ix_vehicles_plate" in _index_names(inspector, "vehicles"):
                        batch_op.drop_index("ix_vehicles_plate")
                    batch_op.create_index("ix_vehicles_plate", ["plate"], unique=False)
                    batch_op.create_unique_constraint("uq_vehicles_org_plate", ["organization_id", "plate"])


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    inspector = sa.inspect(bind)

    if dialect == "postgresql":
        op.drop_constraint("uq_vehicles_org_plate", "vehicles", type_="unique")
        if "ix_vehicles_plate" in _index_names(inspector, "vehicles"):
            op.drop_index("ix_vehicles_plate", table_name="vehicles")
        op.create_index("ix_vehicles_plate", "vehicles", ["plate"], unique=True)

        for tbl in reversed(ORG_TABLES):
            if f"ix_{tbl}_organization_id" in _index_names(inspector, tbl):
                op.drop_index(f"ix_{tbl}_organization_id", table_name=tbl)
            op.drop_constraint(f"fk_{tbl}_organization_id", tbl, type_="foreignkey")
            op.drop_column(tbl, "organization_id")
    else:
        for tbl in reversed(ORG_TABLES):
            with op.batch_alter_table(
                tbl,
                recreate="always",
                naming_convention=NAMING_CONVENTION,
            ) as batch_op:
                if tbl == "vehicles":
                    batch_op.drop_constraint("uq_vehicles_org_plate", type_="unique")
                    if "ix_vehicles_plate" in _index_names(inspector, "vehicles"):
                        batch_op.drop_index("ix_vehicles_plate")
                    batch_op.create_index("ix_vehicles_plate", ["plate"], unique=True)
                if f"ix_{tbl}_organization_id" in _index_names(inspector, tbl):
                    batch_op.drop_index(f"ix_{tbl}_organization_id")
                batch_op.drop_constraint(f"fk_{tbl}_organization_id", type_="foreignkey")
                batch_op.drop_column("organization_id")

    if "organizations" in set(inspector.get_table_names()):
        for idx in ("ix_organizations_slug", "ix_organizations_id"):
            if idx in _index_names(inspector, "organizations"):
                op.drop_index(idx, table_name="organizations")
        op.drop_table("organizations")
