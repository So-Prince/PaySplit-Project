from sqlalchemy.orm import Session

from app.models.admin import AdminAuditLog


def record_admin_audit(
    db: Session,
    *,
    admin_id: int | None,
    action: str,
    purpose_code: str,
    outcome: str,
    target_type: str | None = None,
    target_id: str | None = None,
    request_id: str | None = None,
    metadata: dict | None = None,
) -> None:
    safe_metadata = {
        str(key)[:40]: value
        for key, value in (metadata or {}).items()
        if key in {
            "role", "resource", "result_count", "status_filter", "account_match",
            "amount_minor", "currency_code", "simulation_reference",
            "simulated", "external_payout_dispatch",
        }
        and isinstance(value, (str, int, bool))
    }
    db.add(
        AdminAuditLog(
            admin_id=admin_id,
            action=action[:100],
            target_type=target_type[:80] if target_type else None,
            target_id=target_id[:100] if target_id else None,
            purpose_code=purpose_code[:80],
            request_id=request_id[:100] if request_id else None,
            outcome=outcome[:30],
            metadata_json=safe_metadata or None,
        )
    )
