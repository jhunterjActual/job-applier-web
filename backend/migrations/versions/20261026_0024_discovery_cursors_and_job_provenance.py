"""Add owner-scoped discovery_cursors and job_provenance tables.

Revision ID: 20261026_0024
Revises: 20261005_0023
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20261026_0024"
down_revision: Union[str, Sequence[str], None] = "20261005_0023"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "careertrellis"


def upgrade() -> None:
    op.execute(f"SET LOCAL ROLE {SCHEMA}_schema_owner")

    op.create_table(
        "discovery_cursors",
        sa.Column(
            "owner_user_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.app_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider_key", sa.Text(), nullable=False),
        sa.Column(
            "last_cursor_page",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "last_seen_published_at",
            sa.Text(),
            nullable=False,
            server_default=sa.text("''"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.PrimaryKeyConstraint(
            "owner_user_id", "provider_key", name="pk_discovery_cursors"
        ),
        sa.CheckConstraint(
            "char_length(provider_key) BETWEEN 1 AND 120",
            name="ck_discovery_cursors_provider_key",
        ),
        sa.CheckConstraint(
            "last_cursor_page >= 0",
            name="ck_discovery_cursors_page",
        ),
        sa.CheckConstraint(
            "char_length(last_seen_published_at) <= 64",
            name="ck_discovery_cursors_last_seen",
        ),
        schema=SCHEMA,
    )
    op.execute(f'ALTER TABLE "{SCHEMA}"."discovery_cursors" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{SCHEMA}"."discovery_cursors" FORCE ROW LEVEL SECURITY')
    op.execute(
        f'CREATE POLICY tenant_isolation ON "{SCHEMA}"."discovery_cursors" '
        f"USING (owner_user_id = {SCHEMA}.current_app_user_id()) "
        f"WITH CHECK (owner_user_id = {SCHEMA}.current_app_user_id())"
    )
    op.execute(
        f"REVOKE ALL ON {SCHEMA}.discovery_cursors "
        "FROM PUBLIC, careertrellis_erasure_worker"
    )
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {SCHEMA}.discovery_cursors "
        "TO careertrellis_runtime, careertrellis_worker"
    )

    op.create_table(
        "job_provenance",
        sa.Column(
            "owner_user_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.app_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column(
            "requisition_id",
            sa.Text(),
            nullable=False,
            server_default=sa.text("''"),
        ),
        sa.Column(
            "primary_source",
            sa.Text(),
            nullable=False,
            server_default=sa.text("''"),
        ),
        sa.Column(
            "also_seen_on",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "first_seen_at",
            sa.Text(),
            nullable=False,
            server_default=sa.text("''"),
        ),
        sa.Column(
            "last_seen_at",
            sa.Text(),
            nullable=False,
            server_default=sa.text("''"),
        ),
        sa.Column(
            "uncertain_duplicate",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "fit_breakdown",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "freshness",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.PrimaryKeyConstraint(
            "owner_user_id", "url", name="pk_job_provenance"
        ),
        sa.CheckConstraint("url <> ''", name="ck_job_provenance_url"),
        sa.CheckConstraint(
            "char_length(requisition_id) <= 80",
            name="ck_job_provenance_requisition_id",
        ),
        sa.CheckConstraint(
            "char_length(primary_source) <= 64",
            name="ck_job_provenance_primary_source",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(also_seen_on) = 'array'",
            name="ck_job_provenance_also_seen_on",
        ),
        sa.CheckConstraint(
            "char_length(first_seen_at) <= 64",
            name="ck_job_provenance_first_seen_at",
        ),
        sa.CheckConstraint(
            "char_length(last_seen_at) <= 64",
            name="ck_job_provenance_last_seen_at",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(fit_breakdown) = 'object'",
            name="ck_job_provenance_fit_breakdown",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(freshness) = 'object'",
            name="ck_job_provenance_freshness",
        ),
        schema=SCHEMA,
    )
    op.execute(f'ALTER TABLE "{SCHEMA}"."job_provenance" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{SCHEMA}"."job_provenance" FORCE ROW LEVEL SECURITY')
    op.execute(
        f'CREATE POLICY tenant_isolation ON "{SCHEMA}"."job_provenance" '
        f"USING (owner_user_id = {SCHEMA}.current_app_user_id()) "
        f"WITH CHECK (owner_user_id = {SCHEMA}.current_app_user_id())"
    )
    op.execute(
        f"REVOKE ALL ON {SCHEMA}.job_provenance "
        "FROM PUBLIC, careertrellis_erasure_worker"
    )
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {SCHEMA}.job_provenance "
        "TO careertrellis_runtime, careertrellis_worker"
    )


def downgrade() -> None:
    raise RuntimeError("Discovery persistence requires compatible forward correction.")
