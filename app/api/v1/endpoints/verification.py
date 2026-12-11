from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.models.verification import VerificationRecord
from app.schemas.verification import VerificationStatusResponse

router = APIRouter(prefix="/verification", tags=["Identity Verification"])


@router.get("/me", response_model=VerificationStatusResponse)
def get_my_verification_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Expose the current provider's record only. Retired-provider records are
    # retained in storage for audit and are not the user's active KYC status.
    statement = (
        select(VerificationRecord)
        .where(
            VerificationRecord.user_id == current_user.id,
            VerificationRecord.provider_name == "dojah",
        )
        .order_by(
            VerificationRecord.created_at.desc(),
            VerificationRecord.id.desc(),
        )
        .limit(1)
    )
    record = db.scalar(statement)

    if record is None:
        return VerificationStatusResponse(
            verification=None,
            message="You have not started Dojah identity verification.",
        )

    return VerificationStatusResponse(
        verification=record,
        message="Identity-verification status retrieved successfully.",
    )
