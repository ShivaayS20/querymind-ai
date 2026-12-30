"""Public demo: which visitor asked a question.

`visitor` is a keyed hash of the visitor's address, set only on demo questions. It is used
for the daily question limit and to keep each visitor's history separate.

Revision ID: 0008_demo_visitors
Revises: 0007_sales_profile
Create Date: 2026-12-25
"""

from alembic import op

revision = "0008_demo_visitors"
down_revision = "0007_sales_profile"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE meta.audit_runs ADD COLUMN visitor text")
    op.execute(
        "CREATE INDEX ix_audit_runs_visitor ON meta.audit_runs (started_at) "
        "WHERE visitor IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX meta.ix_audit_runs_visitor")
    op.execute("ALTER TABLE meta.audit_runs DROP COLUMN visitor")
