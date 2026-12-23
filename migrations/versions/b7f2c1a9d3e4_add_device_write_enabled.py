"""Add write_enabled (read-only safety mode) to devices.

New devices start with write_enabled=false — filesystem mutations stay
blocked until the user explicitly activates write access in Settings.

Revision ID: b7f2c1a9d3e4
Revises: d24dbc955095
Create Date: 2026-12-23
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b7f2c1a9d3e4"
down_revision = "d24dbc955095"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "devices",
        sa.Column(
            "write_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("devices", "write_enabled")
