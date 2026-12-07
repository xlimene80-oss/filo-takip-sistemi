"""Phase 6C/6D: Add per-vehicle device_api_keys table (hashed keys) and users.token_version
for immediate JWT revocation.

Revision ID: 0006_phase6_device_keys_and_auth
Revises: 0005_phase6_organizations
Create Date: 2026-12-07 00:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0006_phase6_device_keys_and_auth"
down_revision: Union[str, Sequence[str], None] = "0005_phase6_organizations"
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

    # 1. Users: token_version for immediate token revocation
    u_cols = _col_names(inspector, "users")
    if "token_version" not in u_cols:
        op.add_column(
            "users",
            sa.Column("token_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        )

    # 2. New table: device_api_keys (hashed per-vehicle device keys)
    if "device_api_keys" not in existing_tables:
        op.create_table(
            "device_api_keys",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("organization_id", sa.Integer(), nullable=False),
            sa.Column("vehicle_id", sa.Integer(), nullable=False),
            sa.Column("key_prefix", sa.String(length=16), nullable=False),
            sa.Column("key_hash", sa.String(length=128), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(
                ["organization_id"],
                ["organizations.id"],
                name="fk_device_api_keys_organization_id",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["vehicle_id"],
                ["vehicles.id"],
                name="fk_device_api_keys_vehicle_id",
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_device_api_keys_id", "device_api_keys", ["id"], unique=False)
        op.create_index("ix_device_api_keys_organization_id", "device_api_keys", ["organization_id"], unique=False)
        op.create_index("ix_device_api_keys_vehicle_id", "device_api_keys", ["vehicle_id"], unique=False)
        op.create_index("ix_device_api_keys_key_hash", "device_api_keys", ["key_hash"], unique=True)
        op.create_index(
            "ix_device_api_keys_vehicle_active",
            "device_api_keys",
            ["vehicle_id", "is_active"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "device_api_keys" in existing_tables:
        for idx in (
            "ix_device_api_keys_vehicle_active",
            "ix_device_api_keys_key_hash",
            "ix_device_api_keys_vehicle_id",
            "ix_device_api_keys_organization_id",
            "ix_device_api_keys_id",
        ):
            if idx in _index_names(inspector, "device_api_keys"):
                op.drop_index(idx, table_name="device_api_keys")
        op.drop_table("device_api_keys")

    if "token_version" in _col_names(inspector, "users"):
        if dialect == "postgresql":
            op.drop_column("users", "token_version")
        else:
            with op.batch_alter_table("users") as batch_op:
                batch_op.drop_column("token_version")
