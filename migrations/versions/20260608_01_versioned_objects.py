"""Add versioned market, surface, portfolio and risk objects."""

from alembic import op
import sqlalchemy as sa


revision = "20260608_01"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "calibration_jobs" not in tables:
        op.create_table(
            "calibration_jobs",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("underlying", sa.String(length=24), nullable=False),
            sa.Column("market", sa.String(length=8), nullable=False),
            sa.Column("source", sa.String(length=24), nullable=False),
            sa.Column("valuation_date", sa.String(length=10), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("progress", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.String(length=40), nullable=False),
            sa.Column("updated_at", sa.String(length=40), nullable=False),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("result_json", sa.Text(), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
    if "versioned_objects" not in tables:
        op.create_table(
            "versioned_objects",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("object_type", sa.String(length=24), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False),
            sa.Column("created_at", sa.String(length=40), nullable=False),
            sa.Column("created_by", sa.String(length=128), nullable=False),
            sa.Column("payload_json", sa.Text(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "versioned_objects" in tables:
        op.drop_table("versioned_objects")
