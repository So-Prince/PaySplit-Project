"""Server-side product event capture for PaySplit PRD success metrics.

Only allowlisted, non-sensitive properties are persisted. Raw identity data,
account numbers, email addresses, authentication tokens and provider payloads
must never be added to product-event properties.
"""
from datetime import datetime, timezone
from math import isfinite
from uuid import uuid4

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from app.models.auth import RefreshSession
from app.models.destinations import Beneficiary, Wallet
from app.models.payment_event import IncomingPaymentEvent
from app.models.payout import PayoutTransfer
from app.models.product_event import ProductEvent
from app.models.provider_funding_reconciliation import ProviderFundingStatement
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.models.split_execution import SplitExecution
from app.models.split_rule import SplitRule, SplitRuleStatus
from app.models.user import User
from app.models.verification import VerificationRecord, VerificationStatus


SAFE_PROPERTY_KEYS = {
    "status", "provider", "currency_code", "execution_type",
    "category", "source", "matched_count", "pending_count",
    "unmatched_count", "mismatch_count", "duplicate_count", "outcome",
}


def _value(value):
    return getattr(value, "value", value)


def _safe_properties(values: dict | None) -> dict | None:
    if not values:
        return None
    result = {}
    for key, value in values.items():
        if key not in SAFE_PROPERTY_KEYS or value is None:
            continue
        if isinstance(value, str):
            result[key] = value[:120]
        elif isinstance(value, bool):
            result[key] = value
        elif isinstance(value, int):
            result[key] = value
        elif isinstance(value, float) and isfinite(value):
            result[key] = value
        # Do not stringify arbitrary objects or provider payloads. Their
        # repr/str implementations may contain identifiers or secrets.
    return result or None


def record_product_event(
    db: Session,
    *,
    event_name: str,
    user_id: int | None = None,
    entity_type: str | None = None,
    entity_id: int | str | None = None,
    properties: dict | None = None,
) -> ProductEvent:
    """Add one product event to the caller's transaction."""
    row = ProductEvent(
        event_key=uuid4().hex,
        event_name=event_name,
        user_id=user_id,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        properties=_safe_properties(properties),
        occurred_at=datetime.now(timezone.utc),
    )
    db.add(row)
    return row


def record_support_contact_event(
    db: Session,
    *,
    user_id: int,
    category: str,
    source: str,
) -> ProductEvent:
    """Record a support contact after the support system accepts it.

    The support message and contact details are intentionally not copied into
    PaySplit analytics. Call this from the selected support/CRM integration.
    """
    categories = {"onboarding", "salary_payment", "split_rules", "transfers", "other"}
    sources = {"email", "phone", "in_app", "external"}
    if category not in categories:
        raise ValueError("Unsupported support-contact category.")
    if source not in sources:
        raise ValueError("Unsupported support-contact source.")
    return record_product_event(
        db,
        event_name="support_contact_received",
        user_id=user_id,
        entity_type="support_contact",
        properties={"category": category, "source": source},
    )


def _event_spec(obj, *, is_new: bool):
    user_id = getattr(obj, "user_id", None)

    if isinstance(obj, User):
        if is_new:
            return ("signup_completed", obj.id, "user", obj.id, None)
        history = inspect(obj).attrs.is_email_verified.history
        if history.has_changes() and obj.is_email_verified:
            return ("email_verified", obj.id, "user", obj.id, None)

    elif isinstance(obj, RefreshSession) and is_new:
        # Token rotation is deliberately not counted as a user login.
        return ("refresh_session_issued", obj.user_id, "user_session", obj.id, None)

    elif isinstance(obj, VerificationRecord):
        if is_new and obj.status != VerificationStatus.APPROVED:
            return ("kyc_started", obj.user_id, "verification", obj.id, None)
        history = inspect(obj).attrs.status.history
        if (
            (is_new or history.has_changes())
            and obj.status == VerificationStatus.APPROVED
            and obj.provider_name
            and obj.provider_reference
        ):
            return (
                "kyc_completed", obj.user_id, "verification", obj.id,
                {"status": "approved", "provider": obj.provider_name},
            )

    elif isinstance(obj, SalaryAccount):
        if (
            obj.status == SalaryAccountStatus.ACTIVE
            and obj.provider_name
            and obj.provider_name.lower() != "simulation"
            and obj.provider_account_reference
            and (is_new or inspect(obj).attrs.status.history.has_changes())
        ):
            return (
                "virtual_account_provisioned", obj.user_id, "salary_account", obj.id,
                {"provider": obj.provider_name, "currency_code": obj.currency_code},
            )

    elif isinstance(obj, Wallet) and is_new:
        return ("wallet_created", obj.user_id, "wallet", obj.id, None)

    elif isinstance(obj, Beneficiary) and is_new:
        return ("beneficiary_created", obj.user_id, "beneficiary", obj.id, None)

    elif isinstance(obj, SplitRule):
        if (
            obj.status == SplitRuleStatus.ACTIVE
            and (is_new or inspect(obj).attrs.status.history.has_changes())
        ):
            return ("split_rule_activated", obj.user_id, "split_rule", obj.id, None)

    elif isinstance(obj, SplitExecution):
        state = _value(obj.status)
        if state in {"successful", "partially_completed", "failed"} and (
            is_new or inspect(obj).attrs.status.history.has_changes()
        ):
            return (
                "split_execution_outcome", obj.user_id, "split_execution", obj.id,
                {
                    "status": state,
                    "execution_type": _value(obj.execution_type),
                    "currency_code": obj.currency_code,
                },
            )

    elif isinstance(obj, IncomingPaymentEvent):
        if (
            obj.processing_status == "posted"
            and _value(obj.payment_category) == "salary"
            and obj.provider_name.lower() != "simulation"
            and (is_new or inspect(obj).attrs.processing_status.history.has_changes())
        ):
            return (
                "salary_receipt_confirmed", None, "incoming_payment_event", obj.id,
                {"provider": obj.provider_name, "currency_code": obj.currency_code},
            )

    elif isinstance(obj, PayoutTransfer):
        state = _value(obj.status)
        if state in {"successful", "failed", "reversed"} and (
            is_new or inspect(obj).attrs.status.history.has_changes()
        ):
            return (
                "external_transfer_outcome", obj.user_id, "payout_transfer", obj.id,
                {"status": state, "provider": obj.provider, "currency_code": obj.currency_code},
            )

    elif isinstance(obj, ProviderFundingStatement) and is_new:
        return (
            "provider_funding_statement_reconciled", None,
            "provider_funding_statement", obj.id,
            {
                "status": _value(obj.status),
                "provider": obj.provider,
                "currency_code": obj.currency_code,
                "matched_count": obj.matched_count,
                "pending_count": obj.pending_count,
                "unmatched_count": obj.unmatched_count,
                "mismatch_count": obj.mismatch_count,
                "duplicate_count": obj.duplicate_count,
            },
        )

    return None


@event.listens_for(Session, "after_flush")
def capture_product_events(session: Session, flush_context) -> None:
    """Capture lifecycle events atomically with their source changes."""
    specs = []
    new_objects = list(session.new)
    new_ids = {id(obj) for obj in new_objects}

    for obj in new_objects:
        if isinstance(obj, ProductEvent):
            continue
        spec = _event_spec(obj, is_new=True)
        if spec:
            specs.append(spec)

    for obj in list(session.dirty):
        if isinstance(obj, ProductEvent) or id(obj) in new_ids:
            continue
        if not session.is_modified(obj, include_collections=False):
            continue
        spec = _event_spec(obj, is_new=False)
        if spec:
            specs.append(spec)

    for event_name, user_id, entity_type, entity_id, properties in specs:
        record_product_event(
            session,
            event_name=event_name,
            user_id=user_id,
            entity_type=entity_type,
            entity_id=entity_id,
            properties=properties,
        )
