"""profile pictures move from disk (UPLOAD_DIR/avatars) into the database, for hosts without a disk (Vercel)

Pictures already on disk keep working where that disk still exists: the backend serves them from there until the user
uploads a new one. users.avatar_path stays and still says whether a user has a picture.

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_avatars",
        sa.Column("uid", sa.Uuid(), sa.ForeignKey("users.uid", ondelete="CASCADE"), primary_key=True),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("user_avatars")
