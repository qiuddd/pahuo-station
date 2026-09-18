"""导入任务与原始数据快照。"""
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.base import TimestampMixin
from app.models.catalog import Product

JOB_STATUSES = ("pending", "running", "paused_for_human",
                "completed", "completed_with_errors", "failed")
ITEM_STATUSES = ("pending", "scraping", "success", "partial",
                 "duplicate", "human_required", "failed")


class ImportJob(TimestampMixin, Base):
    __tablename__ = "import_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(Text, default="pending")
    total_count: Mapped[int] = mapped_column(Integer, default=0)
    success_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    current_index: Mapped[int] = mapped_column(Integer, default=0)
    current_url: Mapped[Optional[str]] = mapped_column(Text)
    current_title: Mapped[Optional[str]] = mapped_column(Text)
    current_stage: Mapped[Optional[str]] = mapped_column(Text)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    items: Mapped[list["ImportJobItem"]] = relationship(
        back_populates="job", cascade="all, delete-orphan",
        order_by="ImportJobItem.id")


class ImportJobItem(TimestampMixin, Base):
    __tablename__ = "import_job_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    import_job_id: Mapped[int] = mapped_column(
        ForeignKey("import_jobs.id", ondelete="CASCADE"), index=True)
    source_url: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="pending")
    product_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"))
    error_code: Mapped[Optional[str]] = mapped_column(Text)
    error_message: Mapped[Optional[str]] = mapped_column(Text)
    # V2.1 F18：疑似已导入的提示（不阻断导入，只在导入页标出来让用户自己决定）
    duplicate_hint: Mapped[Optional[str]] = mapped_column(Text)

    job: Mapped["ImportJob"] = relationship(back_populates="items")
    product: Mapped[Optional["Product"]] = relationship()


class SourceSnapshot(TimestampMixin, Base):
    __tablename__ = "source_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)
    snapshot_type: Mapped[str] = mapped_column(Text, default="initial_import")
    file_path: Mapped[str] = mapped_column(Text)
