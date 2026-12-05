"""patient follow-up: bulk items describe a patient call instead of a loan; existing agents become receptionists

The agent changed from loan recovery to a patient follow-up receptionist. Nothing is dropped: the loan columns of
bulk_job_items stay, made nullable so new rows can leave them out, and keep the history of earlier runs.

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

OLD_ROLE = "Loan-Recovery Agent"
NEW_ROLE = "Patient Follow-up Receptionist"


def upgrade() -> None:
    with op.batch_alter_table("bulk_job_items") as t:
        t.add_column(
            sa.Column("reason", sa.String(length=30), nullable=False, server_default="appointment_reminder")
        )
        t.add_column(sa.Column("appointment_date", sa.Date(), nullable=True))
        t.add_column(sa.Column("appointment_time", sa.String(length=5), nullable=False, server_default=""))
        t.add_column(sa.Column("doctor", sa.String(length=80), nullable=False, server_default=""))
        t.add_column(sa.Column("clinic", sa.String(length=80), nullable=False, server_default=""))
        t.add_column(sa.Column("patient_reference", sa.String(length=40), nullable=False, server_default=""))
        for name, type_ in (
            ("amount", sa.String(length=20)),
            ("currency", sa.String(length=3)),
            ("lender", sa.String(length=80)),
            ("loan_reference", sa.String(length=40)),
        ):
            t.alter_column(name, existing_type=type_, nullable=True)
    op.execute(sa.text("UPDATE agents SET role_behavior = :new WHERE role_behavior = :old").bindparams(
        new=NEW_ROLE, old=OLD_ROLE
    ))


def downgrade() -> None:
    op.execute(sa.text("UPDATE agents SET role_behavior = :old WHERE role_behavior = :new").bindparams(
        new=NEW_ROLE, old=OLD_ROLE
    ))
    # Rows written after the upgrade have no loan values: give them neutral ones before the NOT NULLs come back.
    op.execute("UPDATE bulk_job_items SET amount = '0.00' WHERE amount IS NULL")
    op.execute("UPDATE bulk_job_items SET currency = 'INR' WHERE currency IS NULL")
    op.execute("UPDATE bulk_job_items SET lender = '' WHERE lender IS NULL")
    op.execute("UPDATE bulk_job_items SET loan_reference = '' WHERE loan_reference IS NULL")
    with op.batch_alter_table("bulk_job_items") as t:
        for name, type_ in (
            ("amount", sa.String(length=20)),
            ("currency", sa.String(length=3)),
            ("lender", sa.String(length=80)),
            ("loan_reference", sa.String(length=40)),
        ):
            t.alter_column(name, existing_type=type_, nullable=False)
        for name in ("patient_reference", "clinic", "doctor", "appointment_time", "appointment_date", "reason"):
            t.drop_column(name)
