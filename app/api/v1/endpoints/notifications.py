from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.notification import Notification
from app.models.notification_preferences import NotificationPreference
from app.models.user import User
from app.schemas.notifications import (
    MarkAllNotificationsReadResponse,
    NotificationResponse,
    UnreadNotificationCountResponse,
    NotificationPreferencesResponse,
    NotificationPreferencesUpdate,
)
from app.services.notifications import (
    mark_all_notifications_read,
    mark_notification_read,
    unread_notification_count,
)


router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("", response_model=list[NotificationResponse])
def list_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    statement = select(Notification).where(
        Notification.user_id == current_user.id
    )
    if unread_only:
        statement = statement.where(Notification.read_at.is_(None))

    statement = (
        statement.order_by(
            Notification.created_at.desc(),
            Notification.id.desc(),
        )
        .limit(limit)
        .offset(offset)
    )
    return db.scalars(statement).all()


@router.get(
    "/unread-count",
    response_model=UnreadNotificationCountResponse,
)
def get_unread_count(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {
        "unread_count": unread_notification_count(db, current_user.id)
    }


@router.patch("/{notification_id}/read", response_model=NotificationResponse)
def mark_one_read(
    notification_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    notification = mark_notification_read(
        db,
        notification_id=notification_id,
        user_id=current_user.id,
    )
    if notification is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found.",
        )

    db.commit()
    db.refresh(notification)
    return notification


@router.post(
    "/read-all",
    response_model=MarkAllNotificationsReadResponse,
)
def mark_all_read(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    updated_count = mark_all_notifications_read(db, current_user.id)
    db.commit()
    return {"updated_count": updated_count}



@router.get(
    "/preferences",
    response_model=NotificationPreferencesResponse,
)
def get_notification_preferences(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    preferences = db.scalar(
        select(NotificationPreference).where(
            NotificationPreference.user_id == current_user.id
        )
    )
    if preferences is None:
        return NotificationPreferencesResponse()

    return NotificationPreferencesResponse(
        salary_received_email_enabled=preferences.salary_received_email_enabled,
        successful_disbursement_email_enabled=preferences.successful_disbursement_email_enabled,
        monthly_split_summary_email_enabled=preferences.monthly_split_summary_email_enabled,
    )


@router.put(
    "/preferences",
    response_model=NotificationPreferencesResponse,
)
def update_notification_preferences(
    payload: NotificationPreferencesUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    preferences = db.scalar(
        select(NotificationPreference)
        .where(NotificationPreference.user_id == current_user.id)
        .with_for_update()
    )
    if preferences is None:
        preferences = NotificationPreference(user_id=current_user.id)
        db.add(preferences)
        db.flush()

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(preferences, field, value)

    db.commit()
    db.refresh(preferences)
    return NotificationPreferencesResponse(
        salary_received_email_enabled=preferences.salary_received_email_enabled,
        successful_disbursement_email_enabled=preferences.successful_disbursement_email_enabled,
        monthly_split_summary_email_enabled=preferences.monthly_split_summary_email_enabled,
    )
