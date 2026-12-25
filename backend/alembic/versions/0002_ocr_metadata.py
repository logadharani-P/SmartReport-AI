"""add OCR metadata and review state to conversion history

Revision ID: 0002_ocr_metadata
Revises: 0001_initial
Create Date: 2026-12-25 10:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0002_ocr_metadata"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("conversion_history", sa.Column("ocr_metadata", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("conversion_history", "ocr_metadata")
