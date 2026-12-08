import jwt

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import decode_access_token
from app.models.user import User
from app.services.eligibility import (
    FinancialOperation,
    enforce_eligibility,
)


bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(
        bearer_scheme
    ),
    db: Session = Depends(get_db),
) -> User:

    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required.",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None:
        raise unauthorized

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["sub"])

    except (jwt.InvalidTokenError, ValueError, KeyError, TypeError):
        raise unauthorized

    user = db.get(User, user_id)

    if user is None or not user.is_active:
        raise unauthorized

    return user


def require_eligibility(operation: FinancialOperation):
    """
    Create a reusable FastAPI dependency for operation-level eligibility.

    Example:

        @router.post("/transfers")
        def create_transfer(
            current_user: User = Depends(
                require_eligibility(
                    FinancialOperation.EXECUTE_BENEFICIARY_TRANSFER
                )
            )
        ):
            ...

    The dependency authenticates the user and checks eligibility
    before the endpoint executes.
    """

    def eligibility_dependency(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:

        enforce_eligibility(
            db=db,
            user=current_user,
            operation=operation,
        )

        return current_user

    return eligibility_dependency