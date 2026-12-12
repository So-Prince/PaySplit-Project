from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class NotificationPreference(Base):
    """User-controlled optional transactional email preferences.

    In-app notifications and mandatory security, compliance and service
    notices are not disabled by these optional email preferences.
    """

    __tablename__ = "notification_preferences"

    __table_args__ = (
        UniqueConstraint("user_id", name="uq_notification_preferences_user"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    salary_received_email_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    successful_disbursement_email_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    monthly_split_summary_email_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
