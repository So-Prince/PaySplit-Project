from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum as SQLAlchemyEnum,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SalaryProvisioningStatus(str, Enum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class SalaryProvisioningEventStatus(str, Enum):
    RECEIVED = "received"
    PROCESSED = "processed"
    IGNORED = "ignored"
    FAILED = "failed"


class SalaryProvisioningRequest(Base):
    """
    Persistent record of a request to provision a salary account.

    Idempotency is enforced per user. Reusing the same key for the
    same user must refer to the same logical provisioning request.

    This model does not itself activate a SalaryAccount.
    """

    __tablename__ = "salary_provisioning_requests"

    __table_args__ = (
    UniqueConstraint(
        "user_id",
        "idempotency_key",
        name="uq_salary_provisioning_user_idempotency",
    ),
    UniqueConstraint(
        "provider_name",
        "provider_request_reference",
        name="uq_salary_provisioning_provider_reference",
    ),
    CheckConstraint(
        "length(idempotency_key) >= 16",
        name="ck_salary_provisioning_idempotency_key_length",
    ),
    Index(
        "ix_salary_provisioning_user_status",
        "user_id",
        "status",
    ),
    Index(
        "uq_salary_provisioning_open_per_user",
        "user_id",
        unique=True,
        postgresql_where=text(
            "status IN ('pending', 'succeeded')"
        ),
        sqlite_where=text(
            "status IN ('pending', 'succeeded')"
            ),
        ),
    )
    
    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    idempotency_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )

    provider_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    provider_request_reference: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    status: Mapped[SalaryProvisioningStatus] = mapped_column(
        SQLAlchemyEnum(
            SalaryProvisioningStatus,
            name="salary_provisioning_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        default=SalaryProvisioningStatus.PENDING,
        nullable=False,
    )

    failure_code: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    failure_message: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    requires_reconciliation: Mapped[bool] = mapped_column(
    Boolean,
    default=False,
    server_default=text("false"),
    nullable=False,
        )

    is_simulated: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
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


class SalaryProvisioningEvent(Base):
    """
    A provider notification received by PaySplit.

    Only event metadata is persisted here. Raw provider payloads,
    account numbers and other sensitive data must not be stored
    in this table.

    Provider event references are unique per provider to prevent
    duplicate notifications from being processed twice.
    """

    __tablename__ = "salary_provisioning_events"

    __table_args__ = (
        UniqueConstraint(
            "provider_name",
            "event_reference",
            name="uq_salary_provisioning_event_provider_reference",
        ),
        Index(
            "ix_salary_provisioning_events_request_status",
            "provisioning_request_id",
            "processing_status",
        ),
        Index(
            "ix_salary_provisioning_events_received_at",
            "received_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    provisioning_request_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "salary_provisioning_requests.id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )

    provider_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    event_reference: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    event_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    processing_status: Mapped[
        SalaryProvisioningEventStatus
    ] = mapped_column(
        SQLAlchemyEnum(
            SalaryProvisioningEventStatus,
            name="salary_provisioning_event_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        default=SalaryProvisioningEventStatus.RECEIVED,
        nullable=False,
    )

    is_simulated: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    processing_error: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    processed_at: Mapped[datetime | None] = mapped_column(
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
