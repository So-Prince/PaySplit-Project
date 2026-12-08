import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database import get_db


logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/health", tags=["Health"])
def health_check():
    """
    Basic application health check.

    This confirms that the FastAPI application is responding.
    It does not check database availability.
    """

    return {
        "status": "healthy",
        "service": "PaySplit API",
    }


@router.get("/health/database", tags=["Health"])
def database_health_check(
    db: Session = Depends(get_db),
):
    """
    Database health check.

    Executes a lightweight query to verify PostgreSQL connectivity.
    """

    try:
        db.execute(text("SELECT 1"))

        return {
            "status": "healthy",
            "database": "connected",
        }

    except SQLAlchemyError:
        logger.exception("Database health check failed.")

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database is currently unavailable.",
        )
