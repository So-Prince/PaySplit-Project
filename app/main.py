import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI

from app.api.v1.router import api_router
from app.core.config import settings

# Importing the service registers SQLAlchemy lifecycle listeners. Product
# events are written in the same database transaction as the source change.
from app.services import product_analytics as _product_analytics  # noqa: F401
from app.workers.emails import run_email_worker_once, validate_email_worker_configuration
from app.workers.monthly_split_summaries import run_previous_month_summary_once
from app.workers.monnify_collections import run_monnify_collection_worker
from app.workers.payouts import run_payout_worker_once, validate_worker_configuration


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

logger = logging.getLogger("paysplit.application")


async def run_transactional_email_worker() -> None:
    """Run the authentication and transactional notification email worker."""
    try:
        validate_email_worker_configuration(settings)
    except RuntimeError as exc:
        # Do not claim outbox events until SMTP is configured. The events remain
        # pending and will be picked up after SMTP settings are added and the
        # service restarts.
        logger.warning("Transactional email delivery is not configured: %s", exc)
        return

    while True:
        try:
            result = await asyncio.to_thread(run_email_worker_once)
            if result["claimed"]:
                logger.info("Transactional email worker cycle: %s", result)
        except Exception:
            logger.exception("Transactional email worker cycle failed")
        await asyncio.sleep(5)




async def run_payout_processing_worker() -> None:
    """Process Monnify payout notifications and explicitly enabled Sandbox dispatch."""
    if settings.payout_provider != "monnify":
        return
    try:
        validate_worker_configuration(settings)
    except RuntimeError as exc:
        logger.warning("Monnify payout worker is not configured: %s", exc)
        return

    while True:
        try:
            result = await asyncio.to_thread(run_payout_worker_once, config=settings)
            if result["provider_events"].get("claimed") or result["dispatch"].get("claimed"):
                logger.info("Monnify payout worker cycle: %s", result)
        except Exception:
            logger.exception("Monnify payout worker cycle failed")
        await asyncio.sleep(5)


async def run_monthly_summary_scheduler() -> None:
    """Run the previous-month summary batch daily without a separate paid cron service."""
    if settings.app_env.lower() not in {"staging", "production", "prod"}:
        return
    while True:
        try:
            result = await asyncio.to_thread(run_previous_month_summary_once)
            if result.get("notifications_created"):
                logger.info("Monthly summary scheduler completed: %s", result)
        except Exception:
            logger.exception("Monthly summary scheduler cycle failed")
        await asyncio.sleep(24 * 60 * 60)


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Start and stop the email outbox consumer with the API process."""
    email_worker_task = asyncio.create_task(run_transactional_email_worker())
    summary_scheduler_task = asyncio.create_task(run_monthly_summary_scheduler())
    collection_worker_task = asyncio.create_task(run_monnify_collection_worker())
    payout_worker_task = asyncio.create_task(run_payout_processing_worker())
    try:
        yield
    finally:
        email_worker_task.cancel()
        summary_scheduler_task.cancel()
        collection_worker_task.cancel()
        payout_worker_task.cancel()
        with suppress(asyncio.CancelledError):
            await email_worker_task
        with suppress(asyncio.CancelledError):
            await summary_scheduler_task
        with suppress(asyncio.CancelledError):
            await collection_worker_task
        with suppress(asyncio.CancelledError):
            await payout_worker_task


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
        lifespan=lifespan,
    )

    @application.middleware("http")
    async def add_security_headers(request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )
        response.headers.setdefault(
            "Cross-Origin-Resource-Policy",
            "same-origin",
        )
        if settings.app_env.lower() in {"production", "prod", "demo"}:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response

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
