from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum as SQLAlchemyEnum,
    ForeignKey,
    Index,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class VerificationStatus(str, Enum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    PENDING_REVIEW = "pending_review"
    ACTION_REQUIRED = "action_required"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVERIFICATION_REQUIRED = "reverification_required"


class IdentityType(str, Enum):
    BVN = "bvn"
    NIN = "nin"
    PASSPORT = "passport"
    NATIONAL_ID = "national_id"
    OTHER = "other"


class LivenessStatus(str, Enum):
    NOT_REQUIRED = "not_required"
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    ACTION_REQUIRED = "action_required"
    REJECTED = "rejected"


class VerificationRecord(Base):
    """
    Stores the lifecycle and outcome of one identity-verification attempt.

    Raw BVN, NIN, passport numbers and identity-document contents
    must never be stored in this table.
    """

    __tablename__ = "verification_records"

    __table_args__ = (
        Index(
            "ix_verification_records_user_status",
            "user_id",
            "status",
        ),
        Index(
            "ix_verification_records_provider_reference",
            "provider_name",
            "provider_reference",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        index=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    country_code: Mapped[str] = mapped_column(
        String(2),
        nullable=False,
    )

    identity_type: Mapped[IdentityType] = mapped_column(
        SQLAlchemyEnum(
            IdentityType,
            name="identity_type",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        nullable=False,
    )

    status: Mapped[VerificationStatus] = mapped_column(
        SQLAlchemyEnum(
            VerificationStatus,
            name="verification_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        default=VerificationStatus.NOT_STARTED,
        nullable=False,
    )

    provider_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    provider_reference: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    provider_status: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    # Only an appropriately protected or tokenized provider reference
    # belongs here. Never store the submitted BVN/NIN itself.
    identity_reference: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    failure_reason_code: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    action_required_reason: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    liveness_required: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    liveness_status: Mapped[LivenessStatus] = mapped_column(
        SQLAlchemyEnum(
            LivenessStatus,
            name="liveness_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        default=LivenessStatus.NOT_REQUIRED,
        nullable=False,
    )

    submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    decision_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )