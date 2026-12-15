from datetime import datetime, timedelta, timezone
import ipaddress

import jwt
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.security import generate_random_token, hash_token, verify_password
from app.models.admin import AdminAuditLog, AdminRefreshToken, AdminSession, AdminUser
from app.models.payout import PayoutTransfer, PayoutTransferStatus
from app.models.provider_funding_reconciliation import (
    ProviderFundingStatement,
    ProviderFundingStatementLine,
    ProviderFundingStatementLineStatus,
)
from app.models.product_event import ProductEvent
from app.models.payment_event import IncomingPaymentEvent
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.models.split_execution import SplitExecution
from app.schemas.payment_event import ProviderPaymentEventRequest
from app.services.incoming_payments import receive_and_process_payment_event
from app.services.split_execution import execution_response_data
from app.models.user import User
from app.schemas.admin import (
    AdminAuditPage, AdminLoginRequest, AdminMessageResponse, AdminOverviewResponse,
    AdminPayoutQueuePage, AdminReconciliationExceptionPage, AdminRefreshRequest,
    AdminTokenResponse,
)
from app.services.admin_audit import record_admin_audit
from app.services.admin_security import create_admin_access_token, decrypt_totp_secret, verify_totp
from app.services.rate_limiting import consume_rate_limit, get_trusted_client_host, rate_limit

admin_bearer = HTTPBearer(auto_error=False)
ADMIN_ROLES = {"support_read_only", "operations", "compliance", "finance", "super_admin"}


def _admin_network_allowed(client_host: str | None, configured_cidrs: str) -> bool:
    """Return whether an administrator request is inside the optional allowlist."""
    configured = [value.strip() for value in configured_cidrs.split(",") if value.strip()]
    if not configured:
        return True
    if not client_host:
        return False
    try:
        address = ipaddress.ip_address(client_host)
        networks = [ipaddress.ip_network(value, strict=False) for value in configured]
    except ValueError:
        return False
    return any(
        address.version == network.version and address in network
        for network in networks
    )


def enforce_admin_network(request: Request) -> None:
    if not settings.admin_allowed_cidrs.strip():
        return
    client_host = get_trusted_client_host(request)
    if not _admin_network_allowed(client_host, settings.admin_allowed_cidrs):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access is not permitted from this network.",
        )


router = APIRouter(
    prefix="/admin",
    tags=["Administrator Operations"],
    # Apply a shared IP quota to every administrator route, including reads.
    # Authentication routes retain their stricter route/account-specific limits.
    dependencies=[
        Depends(enforce_admin_network),
        Depends(rate_limit("admin_api", limit=120, window_seconds=60)),
    ],
)
def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def get_current_admin(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(admin_bearer),
    db: Session = Depends(get_db),
) -> AdminUser:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Administrator authentication required.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized
    try:
        from app.services.admin_security import decode_admin_access_token
        payload = decode_admin_access_token(credentials.credentials)
        admin_id = int(payload["sub"])
        session_id = int(payload["sid"])
    except (jwt.InvalidTokenError, ValueError, KeyError, TypeError):
        raise unauthorized
    admin = db.get(AdminUser, admin_id)
    session = db.get(AdminSession, session_id)
    now = datetime.now(timezone.utc)
    if (
        admin is None or not admin.is_active or admin.role not in ADMIN_ROLES
        or session is None or session.admin_id != admin.id
        or session.revoked_at is not None or _aware(session.expires_at) <= now
    ):
        raise unauthorized
    return admin


def require_admin_roles(*roles: str):
    allowed = set(roles)
    if not allowed or not allowed.issubset(ADMIN_ROLES):
        raise ValueError("A valid administrator role allowlist is required.")

    def dependency(admin: AdminUser = Depends(get_current_admin)) -> AdminUser:
        if admin.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your administrator role does not permit this action.",
            )
        return admin
    return dependency


@router.post("/auth/login", response_model=AdminTokenResponse)
def admin_login(
    payload: AdminLoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    _rate_limit: None = Depends(rate_limit("admin_login", limit=5, window_seconds=60)),
):
    email = str(payload.email).strip().lower()
    account_allowed, account_retry_after = consume_rate_limit(
        db,
        policy="admin_login_account",
        client_host=f"account:{email}",
        limit=5,
        window_seconds=300,
    )
    if not account_allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many administrator sign-in attempts for this account.",
            headers={"Retry-After": str(account_retry_after)},
        )
    admin = db.scalar(select(AdminUser).where(AdminUser.email == email).with_for_update())
    now = datetime.now(timezone.utc)
    if admin and admin.locked_until is not None and _aware(admin.locked_until) > now:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Administrator sign-in is temporarily locked. Try again later.",
        )
    if admin and admin.locked_until is not None and _aware(admin.locked_until) <= now:
        admin.locked_until = None
        admin.failed_login_attempts = 0

    valid_password = bool(admin and verify_password(payload.password, admin.password_hash))
    counter = None
    if admin and admin.is_active and valid_password and admin.role in ADMIN_ROLES:
        try:
            secret = decrypt_totp_secret(admin.totp_secret_encrypted)
            counter = verify_totp(secret, payload.totp_code)
        except RuntimeError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Administrator MFA encryption is not configured.",
            )
        except ValueError:
            counter = None
    valid_mfa = bool(
        counter is not None
        and (admin.last_totp_counter is None or counter > admin.last_totp_counter)
    )
    if not (admin and admin.is_active and valid_password and valid_mfa):
        if admin is not None:
            admin.failed_login_attempts += 1
            if admin.failed_login_attempts >= 5:
                admin.locked_until = now + timedelta(minutes=15)
            record_admin_audit(
                db, admin_id=admin.id, action="admin.login.failed",
                purpose_code="authentication", outcome="denied",
                request_id=request.headers.get("x-request-id"),
                metadata={"role": admin.role},
            )
        else:
            # Record rejected attempts without persisting the submitted email
            # or another attacker-controlled account identifier.
            record_admin_audit(
                db, admin_id=None, action="admin.login.failed",
                purpose_code="authentication", outcome="denied",
                request_id=request.headers.get("x-request-id"),
                metadata={"account_match": False},
            )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid administrator credentials or MFA code.",
        )
    admin.failed_login_attempts = 0
    admin.locked_until = None
    admin.last_totp_counter = counter
    session = AdminSession(
        admin_id=admin.id,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=8),
    )
    db.add(session)
    db.flush()
    refresh_token = generate_random_token()
    db.add(
        AdminRefreshToken(
            admin_session_id=session.id,
            token_hash=hash_token(refresh_token),
            expires_at=session.expires_at,
        )
    )
    record_admin_audit(
        db, admin_id=admin.id, action="admin.login", purpose_code="authentication",
        outcome="success", request_id=request.headers.get("x-request-id"),
        metadata={"role": admin.role},
    )
    token = create_admin_access_token(admin.id, session.id)
    db.commit()
    return AdminTokenResponse(
        access_token=token, refresh_token=refresh_token, expires_in=600,
        admin_id=admin.id, email=admin.email, role=admin.role,
    )


@router.post("/auth/refresh", response_model=AdminTokenResponse)
def admin_refresh(
    payload: AdminRefreshRequest,
    request: Request,
    db: Session = Depends(get_db),
    _rate_limit: None = Depends(rate_limit("admin_refresh", limit=20, window_seconds=60)),
):
    now = datetime.now(timezone.utc)
    token_record = db.scalar(
        select(AdminRefreshToken)
        .where(AdminRefreshToken.token_hash == hash_token(payload.refresh_token))
        .with_for_update()
    )
    if token_record is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid administrator refresh token.",
        )

    session = db.get(AdminSession, token_record.admin_session_id)
    if token_record.revoked_at is not None:
        if token_record.replaced_by_token_id is not None and session is not None:
            session.revoked_at = now
            active_tokens = db.scalars(
                select(AdminRefreshToken)
                .where(
                    AdminRefreshToken.admin_session_id == session.id,
                    AdminRefreshToken.revoked_at.is_(None),
                )
                .with_for_update()
            ).all()
            for active_token in active_tokens:
                active_token.revoked_at = now
            record_admin_audit(
                db, admin_id=session.admin_id, action="admin.refresh.replay",
                purpose_code="authentication", outcome="denied",
                request_id=request.headers.get("x-request-id"),
            )
            db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Administrator refresh token has been revoked.",
        )

    if _aware(token_record.expires_at) <= now or session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Administrator refresh token has expired.",
        )
    admin = db.get(AdminUser, session.admin_id)
    if (
        admin is None or not admin.is_active or admin.role not in ADMIN_ROLES
        or session.revoked_at is not None or _aware(session.expires_at) <= now
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Administrator session is unavailable.",
        )

    token_record.revoked_at = now
    new_refresh_token = generate_random_token()
    replacement = AdminRefreshToken(
        admin_session_id=session.id,
        token_hash=hash_token(new_refresh_token),
        expires_at=session.expires_at,
    )
    db.add(replacement)
    db.flush()
    token_record.replaced_by_token_id = replacement.id
    record_admin_audit(
        db, admin_id=admin.id, action="admin.refresh",
        purpose_code="authentication", outcome="success",
        request_id=request.headers.get("x-request-id"),
    )
    access_token = create_admin_access_token(admin.id, session.id)
    db.commit()
    return AdminTokenResponse(
        access_token=access_token, refresh_token=new_refresh_token,
        expires_in=600, admin_id=admin.id, email=admin.email, role=admin.role,
    )


@router.post("/auth/logout", response_model=AdminMessageResponse)
def admin_logout(
    request: Request,
    admin: AdminUser = Depends(get_current_admin),
    credentials: HTTPAuthorizationCredentials | None = Depends(admin_bearer),
    db: Session = Depends(get_db),
):
    try:
        from app.services.admin_security import decode_admin_access_token
        payload = decode_admin_access_token(credentials.credentials)
        session = db.get(AdminSession, int(payload["sid"]))
    except (jwt.InvalidTokenError, ValueError, KeyError, TypeError, AttributeError):
        session = None
    if session is not None and session.admin_id == admin.id and session.revoked_at is None:
        now = datetime.now(timezone.utc)
        session.revoked_at = now
        refresh_tokens = db.scalars(
            select(AdminRefreshToken)
            .where(
                AdminRefreshToken.admin_session_id == session.id,
                AdminRefreshToken.revoked_at.is_(None),
            )
            .with_for_update()
        ).all()
        for refresh_token in refresh_tokens:
            refresh_token.revoked_at = now
        record_admin_audit(
            db, admin_id=admin.id, action="admin.logout", purpose_code="authentication",
            outcome="success", request_id=request.headers.get("x-request-id"),
        )
        db.commit()
    return AdminMessageResponse(message="Administrator session revoked.")


@router.get("/operations/overview", response_model=AdminOverviewResponse)
def operations_overview(
    request: Request,
    admin: AdminUser = Depends(require_admin_roles(
        "support_read_only", "operations", "compliance", "finance", "super_admin"
    )),
    db: Session = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    payouts = db.execute(
        select(PayoutTransfer.status, func.count(PayoutTransfer.id)).group_by(PayoutTransfer.status)
    ).all()
    statements = db.execute(
        select(ProviderFundingStatement.status, func.count(ProviderFundingStatement.id)).group_by(ProviderFundingStatement.status)
    ).all()
    customers_total = db.scalar(select(func.count(User.id))) or 0
    customers_active = db.scalar(select(func.count(User.id)).where(User.is_active.is_(True))) or 0
    events_24h = db.scalar(
        select(func.count(ProductEvent.id)).where(
            ProductEvent.occurred_at >= now - timedelta(hours=24)
        )
    ) or 0
    record_admin_audit(
        db, admin_id=admin.id, action="admin.operations.overview.read",
        purpose_code="operational_monitoring", outcome="success",
        request_id=request.headers.get("x-request-id"),
        metadata={"role": admin.role, "resource": "aggregate_overview"},
    )
    db.commit()
    return AdminOverviewResponse(
        generated_at=now.isoformat(),
        customers_total=int(customers_total),
        customers_active=int(customers_active),
        payouts_by_status={str(key.value if hasattr(key, "value") else key): int(value) for key, value in payouts},
        funding_statements_by_status={str(key.value if hasattr(key, "value") else key): int(value) for key, value in statements},
        product_events_last_24h=int(events_24h),
    )


@router.get("/audit-logs", response_model=AdminAuditPage)
def list_admin_audit_logs(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    admin: AdminUser = Depends(require_admin_roles("compliance", "super_admin")),
    db: Session = Depends(get_db),
):
    rows = db.scalars(
        select(AdminAuditLog)
        .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    record_admin_audit(
        db, admin_id=admin.id, action="admin.audit_logs.read",
        purpose_code="audit_review", outcome="success",
        request_id=request.headers.get("x-request-id"),
        metadata={"role": admin.role, "resource": "admin_audit_logs", "result_count": len(rows)},
    )
    db.commit()
    return AdminAuditPage(
        items=[
            {
                "id": row.id,
                "admin_id": row.admin_id,
                "action": row.action,
                "target_type": row.target_type,
                "target_id": row.target_id,
                "purpose_code": row.purpose_code,
                "request_id": row.request_id,
                "outcome": row.outcome,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ],
        limit=limit,
        offset=offset,
    )


@router.get("/operations/monnify-wallet-balance")
def read_monnify_wallet_balance(
    request: Request,
    admin: AdminUser = Depends(require_admin_roles("operations", "finance", "super_admin")),
    db: Session = Depends(get_db),
):
    """Read the configured Monnify Sandbox disbursement wallet balance."""
    if (
        settings.app_env.strip().lower() in {"production", "prod", "demo"}
        or settings.monnify_env != "sandbox"
        or settings.monnify_base_url != "https://sandbox.monnify.com"
        or settings.payout_provider != "monnify"
        or not settings.monnify_disbursement_account_number
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Monnify Sandbox wallet balance is not available in this environment.",
        )

    from app.services.payout_providers import get_payout_provider, PayoutProviderError

    provider = None
    try:
        provider = get_payout_provider()
        balance_minor = provider.get_balance_minor(currency_code="NGN")
        if not isinstance(balance_minor, int) or isinstance(balance_minor, bool) or balance_minor < 0:
            raise PayoutProviderError(
                "Monnify returned an invalid wallet balance.",
                code="invalid_balance_response",
            )
        record_admin_audit(
            db,
            admin_id=admin.id,
            action="admin.operations.monnify_wallet_balance.read",
            purpose_code="payout_operations",
            outcome="success",
            request_id=request.headers.get("x-request-id"),
            metadata={"role": admin.role, "provider": "monnify", "currency_code": "NGN"},
        )
        db.commit()
        return {
            "provider": "monnify",
            "environment": "sandbox",
            "currency_code": "NGN",
            "available_balance_minor": balance_minor,
            "available_balance": f"{balance_minor // 100}.{balance_minor % 100:02d}",
            "account_number_last4": settings.monnify_disbursement_account_number[-4:],
            "read_only": True,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }
    except PayoutProviderError as exc:
        db.rollback()
        record_admin_audit(
            db,
            admin_id=admin.id,
            action="admin.operations.monnify_wallet_balance.read",
            purpose_code="payout_operations",
            outcome="failed",
            request_id=request.headers.get("x-request-id"),
            metadata={"role": admin.role, "provider": "monnify", "error_code": exc.code},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Monnify Sandbox wallet balance could not be verified.",
        ) from exc
    finally:
        close = getattr(provider, "close", None)
        if close:
            close()


@router.get("/operations/payouts", response_model=AdminPayoutQueuePage)
def list_payout_operations(
    request: Request,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    admin: AdminUser = Depends(require_admin_roles("operations", "finance", "super_admin")),
    db: Session = Depends(get_db),
):
    query = select(PayoutTransfer).order_by(
        PayoutTransfer.created_at.desc(), PayoutTransfer.id.desc()
    )
    if status_filter is not None:
        try:
            selected_status = PayoutTransferStatus(status_filter)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Unsupported payout status filter.",
            )
        query = query.where(PayoutTransfer.status == selected_status)
    rows = db.scalars(query.offset(offset).limit(limit)).all()
    record_admin_audit(
        db, admin_id=admin.id, action="admin.operations.payouts.read",
        purpose_code="payout_operations", outcome="success",
        request_id=request.headers.get("x-request-id"),
        metadata={
            "role": admin.role,
            "resource": "payout_queue",
            "result_count": len(rows),
            "status_filter": status_filter or "all",
        },
    )
    db.commit()
    return AdminPayoutQueuePage(
        items=[
            {
                "id": row.id,
                "transfer_reference": row.transfer_reference,
                "provider": row.provider,
                "amount_minor": row.amount_minor,
                "currency_code": row.currency_code,
                "status": row.status.value if hasattr(row.status, "value") else str(row.status),
                "failure_code": row.failure_code,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ],
        limit=limit,
        offset=offset,
    )


@router.get(
    "/operations/reconciliation-exceptions",
    response_model=AdminReconciliationExceptionPage,
)
def list_reconciliation_exceptions(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    admin: AdminUser = Depends(require_admin_roles("operations", "finance", "compliance", "super_admin")),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        select(ProviderFundingStatement, ProviderFundingStatementLine)
        .join(
            ProviderFundingStatementLine,
            ProviderFundingStatementLine.statement_id == ProviderFundingStatement.id,
        )
        .where(
            ProviderFundingStatementLine.status.in_([
                ProviderFundingStatementLineStatus.UNMATCHED,
                ProviderFundingStatementLineStatus.MISMATCH,
                ProviderFundingStatementLineStatus.DUPLICATE,
            ])
        )
        .order_by(
            ProviderFundingStatementLine.created_at.desc(),
            ProviderFundingStatementLine.id.desc(),
        )
        .offset(offset)
        .limit(limit)
    ).all()
    record_admin_audit(
        db, admin_id=admin.id,
        action="admin.operations.reconciliation_exceptions.read",
        purpose_code="reconciliation_review", outcome="success",
        request_id=request.headers.get("x-request-id"),
        metadata={
            "role": admin.role,
            "resource": "provider_reconciliation_exceptions",
            "result_count": len(rows),
        },
    )
    db.commit()
    return AdminReconciliationExceptionPage(
        items=[
            {
                "statement_reference": statement.statement_reference,
                "provider": line.provider,
                "provider_entry_reference": line.provider_entry_reference,
                "direction": line.direction,
                "amount_minor": line.amount_minor,
                "currency_code": line.currency_code,
                "status": line.status.value if hasattr(line.status, "value") else str(line.status),
                "discrepancy_code": line.discrepancy_code,
                "created_at": line.created_at.isoformat(),
            }
            for statement, line in rows
        ],
        limit=limit,
        offset=offset,
    )

class MonnifyPayoutOTPRequest(BaseModel):
    authorization_code: str = Field(pattern=r"^[0-9]{4,10}$")


@router.post("/payouts/{payout_transfer_id}/authorize-monnify-otp")
def authorize_monnify_payout_otp(
    payout_transfer_id: int,
    payload: MonnifyPayoutOTPRequest,
    request: Request,
    admin: AdminUser = Depends(require_admin_roles("operations", "finance", "super_admin")),
    db: Session = Depends(get_db),
    _otp_rate_limit: None = Depends(rate_limit("monnify_payout_otp", limit=5, window_seconds=300)),
):
    """Authorize a pending Monnify Sandbox payout; OTP is never stored or audited."""
    if (
        settings.monnify_env != "sandbox"
        or settings.monnify_base_url != "https://sandbox.monnify.com"
        or settings.payout_provider != "monnify"
        or not settings.payout_sandbox_dispatch_enabled
        or settings.payout_live_enabled
        or settings.payout_funding_confirmed
    ):
        raise HTTPException(status_code=409, detail="Monnify Sandbox payout authorization is not enabled.")

    payout = db.scalar(
        select(PayoutTransfer).where(PayoutTransfer.id == payout_transfer_id)
    )
    if payout is None or payout.provider != "monnify":
        raise HTTPException(status_code=404, detail="Monnify payout transfer not found.")

    from app.services.payout_providers import get_payout_provider, PayoutProviderError
    from app.services.payout_reconciliation import apply_verified_transfer, PayoutReconciliationError

    provider = get_payout_provider()
    try:
        # Confirm the provider is waiting for OTP before accepting a code.
        before = provider.verify_transfer(reference=payout.transfer_reference)
        if before.status != "otp":
            raise HTTPException(status_code=409, detail="This transfer is not awaiting OTP authorization.")

        provider.authorize_transfer(
            reference=payout.transfer_reference,
            authorization_code=payload.authorization_code,
        )
        # Never trust the OTP response alone as settlement evidence.
        verified = provider.verify_transfer(reference=payout.transfer_reference)
        apply_verified_transfer(
            db,
            payout_transfer_id=payout.id,
            provider_transfer=verified,
        )
        record_admin_audit(
            db,
            admin_id=admin.id,
            action="admin.payout.monnify_otp_authorized",
            purpose_code="payout_authorization",
            outcome="success",
            target_type="payout_transfer",
            target_id=str(payout.id),
            request_id=request.headers.get("x-request-id"),
            metadata={"role": admin.role, "resource": "monnify_payout"},
        )
        db.commit()
        db.refresh(payout)
        return {
            "payout_transfer_id": payout.id,
            "status": payout.status.value,
            "transfer_reference": payout.transfer_reference,
            "message": "OTP submitted. Transfer status was re-queried with Monnify.",
        }
    except HTTPException:
        db.rollback()
        raise
    except (PayoutProviderError, PayoutReconciliationError) as exc:
        db.rollback()
        record_admin_audit(
            db,
            admin_id=admin.id,
            action="admin.payout.monnify_otp_authorized",
            purpose_code="payout_authorization",
            outcome="failed",
            target_type="payout_transfer",
            target_id=str(payout.id),
            request_id=request.headers.get("x-request-id"),
            metadata={"role": admin.role, "resource": "monnify_payout"},
        )
        db.commit()
        raise HTTPException(status_code=502, detail="Monnify could not confirm OTP authorization. Reconcile by transfer reference before retrying.") from exc
    finally:
        close = getattr(provider, "close", None)
        if close:
            close()


@router.post("/payouts/{payout_transfer_id}/reconcile-monnify")
def reconcile_monnify_payout(
    payout_transfer_id: int,
    request: Request,
    admin: AdminUser = Depends(require_admin_roles("operations", "finance", "super_admin")),
    db: Session = Depends(get_db),
):
    """Re-query Monnify by merchant reference; webhook data is never settlement evidence."""
    if (
        settings.monnify_env != "sandbox"
        or settings.monnify_base_url != "https://sandbox.monnify.com"
        or settings.payout_provider != "monnify"
        or not settings.payout_sandbox_dispatch_enabled
        or settings.payout_live_enabled
        or settings.payout_funding_confirmed
    ):
        raise HTTPException(status_code=409, detail="Monnify Sandbox payout reconciliation is not enabled.")

    payout = db.scalar(select(PayoutTransfer).where(PayoutTransfer.id == payout_transfer_id))
    if payout is None or payout.provider != "monnify":
        raise HTTPException(status_code=404, detail="Monnify payout transfer not found.")

    from app.services.payout_providers import get_payout_provider, PayoutProviderError
    from app.services.payout_reconciliation import apply_verified_transfer, PayoutReconciliationError

    provider = get_payout_provider()
    try:
        verified = provider.verify_transfer(reference=payout.transfer_reference)
        apply_verified_transfer(db, payout_transfer_id=payout.id, provider_transfer=verified)
        record_admin_audit(
            db, admin_id=admin.id, action="admin.payout.monnify_reconciled",
            purpose_code="payout_reconciliation", outcome="success",
            target_type="payout_transfer", target_id=str(payout.id),
            request_id=request.headers.get("x-request-id"),
            metadata={"role": admin.role, "resource": "monnify_payout"},
        )
        db.commit()
        db.refresh(payout)
        return {
            "payout_transfer_id": payout.id,
            "status": payout.status.value,
            "transfer_reference": payout.transfer_reference,
            "message": "Transfer status verified directly with Monnify.",
        }
    except (PayoutProviderError, PayoutReconciliationError) as exc:
        db.rollback()
        record_admin_audit(
            db, admin_id=admin.id, action="admin.payout.monnify_reconciled",
            purpose_code="payout_reconciliation", outcome="failed",
            target_type="payout_transfer", target_id=str(payout.id),
            request_id=request.headers.get("x-request-id"),
            metadata={"role": admin.role, "resource": "monnify_payout"},
        )
        db.commit()
        raise HTTPException(status_code=502, detail="Monnify status could not be verified. Funds remain reserved pending reconciliation.") from exc
    finally:
        close = getattr(provider, "close", None)
        if close:
            close()



@router.post("/payouts/{payout_transfer_id}/resend-monnify-otp")
def resend_monnify_payout_otp(
    payout_transfer_id: int,
    request: Request,
    admin: AdminUser = Depends(require_admin_roles("operations", "finance", "super_admin")),
    db: Session = Depends(get_db),
    _otp_rate_limit: None = Depends(rate_limit("monnify_payout_otp", limit=5, window_seconds=300)),
):
    """Resend a failed Monnify merchant-email OTP without exposing the code."""
    if (
        settings.monnify_env != "sandbox"
        or settings.monnify_base_url != "https://sandbox.monnify.com"
        or settings.payout_provider != "monnify"
        or not settings.payout_sandbox_dispatch_enabled
        or settings.payout_live_enabled
        or settings.payout_funding_confirmed
    ):
        raise HTTPException(status_code=409, detail="Monnify Sandbox OTP resend is not enabled.")

    payout = db.scalar(select(PayoutTransfer).where(PayoutTransfer.id == payout_transfer_id))
    if payout is None or payout.provider != "monnify":
        raise HTTPException(status_code=404, detail="Monnify payout transfer not found.")

    from app.services.payout_providers import get_payout_provider, PayoutProviderError
    from app.services.payout_reconciliation import apply_verified_transfer, PayoutReconciliationError

    provider = get_payout_provider()
    try:
        current = provider.verify_transfer(reference=payout.transfer_reference)
        # Monnify may report PENDING_AUTHORIZATION while the previously
        # emailed OTP has expired. Resend is safe for the existing immutable
        # transfer reference and must not initiate a second payout.
        if current.status not in {"otp", "otp_delivery_failed"}:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Monnify is not awaiting OTP authorization or reporting "
                    "OTP delivery failure; no OTP was resent."
                ),
            )
        provider.resend_transfer_otp(reference=payout.transfer_reference)
        refreshed = provider.verify_transfer(reference=payout.transfer_reference)
        apply_verified_transfer(
            db, payout_transfer_id=payout.id, provider_transfer=refreshed
        )
        record_admin_audit(
            db, admin_id=admin.id, action="admin.payout.monnify_otp_resent",
            purpose_code="payout_authorization", outcome="success",
            target_type="payout_transfer", target_id=str(payout.id),
            request_id=request.headers.get("x-request-id"),
            metadata={"role": admin.role, "resource": "monnify_payout"},
        )
        db.commit()
        return {
            "payout_transfer_id": payout.id,
            "provider_status_before": current.status,
            "provider_status_after": refreshed.status,
            "transfer_reference": payout.transfer_reference,
            "message": "A fresh OTP resend was requested for the existing transfer. Check the Monnify merchant account email.",
        }
    except HTTPException:
        db.rollback()
        raise
    except (PayoutProviderError, PayoutReconciliationError) as exc:
        db.rollback()
        record_admin_audit(
            db, admin_id=admin.id, action="admin.payout.monnify_otp_resent",
            purpose_code="payout_authorization", outcome="failed",
            target_type="payout_transfer", target_id=str(payout.id),
            request_id=request.headers.get("x-request-id"),
            metadata={"role": admin.role, "resource": "monnify_payout"},
        )
        db.commit()
        raise HTTPException(status_code=502, detail="Monnify could not resend the OTP. Reconcile by transfer reference.") from exc
    finally:
        close = getattr(provider, "close", None)
        if close:
            close()


class StagingSalaryCreditRequest(BaseModel):
    """Controlled synthetic salary credit; never represents provider evidence."""

    user_id: int = Field(gt=0)
    amount_minor: int = Field(gt=0, le=100_000_000, strict=True)
    simulation_reference: str = Field(
        min_length=8,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
    )


@router.post("/sandbox/salary-credits", status_code=status.HTTP_201_CREATED)
def create_staging_salary_credit(
    payload: StagingSalaryCreditRequest,
    request: Request,
    admin: AdminUser = Depends(
        require_admin_roles("operations", "finance", "super_admin")
    ),
    db: Session = Depends(get_db),
    _simulation_rate_limit: None = Depends(
        rate_limit("staging_salary_credit", limit=5, window_seconds=300)
    ),
):
    """
    Post a clearly-labelled synthetic salary receipt in staging only.
    It reuses the normal ledger and split engine, but never calls a bank.
    """
    if (
        settings.app_env.strip().lower() != "staging"
        or not settings.staging_salary_credit_simulation_enabled
        or settings.payout_sandbox_dispatch_enabled
        or settings.payout_live_enabled
        or settings.payout_funding_confirmed
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Staging salary-credit simulation is unavailable.",
        )

    salary_account = db.scalar(
        select(SalaryAccount)
        .where(
            SalaryAccount.user_id == payload.user_id,
            SalaryAccount.status == SalaryAccountStatus.ACTIVE,
        )
        .with_for_update()
    )
    if salary_account is None or not salary_account.provider_account_reference:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="An active salary collection account was not found.",
        )
    if salary_account.currency_code != "NGN":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The staging simulator only supports NGN.",
        )

    provider_name = "paysplit_staging_simulator"
    payment_reference = f"stg_salary:{payload.simulation_reference}"
    event_reference = f"stg_event:{payload.simulation_reference}"
    duplicate = db.scalar(
        select(IncomingPaymentEvent).where(
            IncomingPaymentEvent.provider_name == provider_name,
            IncomingPaymentEvent.event_reference == event_reference,
        )
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This simulation reference has already been used.",
        )

    now = datetime.now(timezone.utc)
    event = ProviderPaymentEventRequest(
        event_reference=event_reference,
        event_type="payment.settled",
        payment_reference=payment_reference,
        account_reference=salary_account.provider_account_reference,
        amount_minor=payload.amount_minor,
        currency_code="NGN",
        settlement_status="settled",
        payment_category="salary",
        settled_at=now,
    )
    synthetic_record = (
        f"staging-simulator|{payload.user_id}|{payload.amount_minor}|"
        f"{payload.simulation_reference}"
    ).encode("utf-8")

    try:
        record, _ = receive_and_process_payment_event(
            db,
            provider_name=provider_name,
            event=event,
            raw_body=synthetic_record,
        )
        record_admin_audit(
            db,
            admin_id=admin.id,
            action="admin.staging.salary_credit.simulated",
            purpose_code="staging_financial_test",
            outcome=(
                "posted"
                if record.processing_status == "posted"
                else str(record.processing_status)
            ),
            target_type="user",
            target_id=str(payload.user_id),
            request_id=request.headers.get("x-request-id"),
            metadata={
                "role": admin.role,
                "amount_minor": payload.amount_minor,
                "currency_code": "NGN",
                "simulation_reference": payload.simulation_reference,
                "simulated": True,
                "external_payout_dispatch": False,
            },
        )
        db.commit()
        db.refresh(record)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The staging salary credit could not be posted safely.",
        ) from exc

    split_execution = None
    if record.journal_transaction_id is not None:
        execution = db.scalar(
            select(SplitExecution)
            .where(
                SplitExecution.salary_receipt_transaction_id
                == record.journal_transaction_id
            )
            .order_by(SplitExecution.id.desc())
            .limit(1)
        )
        if execution is not None:
            split_execution = execution_response_data(db, execution)

    return {
        "simulated": True,
        "provider": provider_name,
        "event_id": record.id,
        "processing_status": (
            record.processing_status.value
            if hasattr(record.processing_status, "value")
            else str(record.processing_status)
        ),
        "salary_receipt_transaction_id": record.journal_transaction_id,
        "amount_minor": payload.amount_minor,
        "currency_code": "NGN",
        "simulation_reference": payload.simulation_reference,
        "split_execution": split_execution,
        "external_payout_dispatch": False,
        "message": (
            "Synthetic staging credit processed through the normal salary "
            "ledger and split engine. No bank funds were received and no "
            "external payout was dispatched."
        ),
    }
