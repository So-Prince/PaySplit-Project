import logging

from fastapi import FastAPI

from app.api.v1.router import api_router
from app.core.config import settings

# Importing the service registers SQLAlchemy lifecycle listeners. Product
# events are written in the same database transaction as the source change.
from app.services import product_analytics as _product_analytics  # noqa: F401


# Configure application logging.
logging.basicConfig(
    level=settings.log_level.upper(),
    format=(
        "%(asctime)s | "
        "%(levelname)s | "
        "%(name)s | "
        "%(message)s"
    ),
)


def create_application() -> FastAPI:
    """
    Application factory.

    Creates and configures the PaySplit FastAPI application.
    """

    application = FastAPI(
        title=settings.app_name,
        description=(
            "PaySplit backend API for salary allocation, "
            "Wallets, Beneficiaries and financial transactions."
        ),
        version="1.0.0",
        debug=settings.debug,
    )

    application.include_router(
        api_router,
        prefix=settings.api_v1_prefix,
    )

    @application.get("/", tags=["Root"])
    def root():
        return {
            "message": "Welcome to PaySplit API",
            "environment": settings.app_env,
            "documentation": "/docs",
        }

    return application


app = create_application()
