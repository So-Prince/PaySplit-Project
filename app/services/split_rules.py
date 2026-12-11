from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.destinations import Beneficiary, Wallet
from app.models.split_rule import (
    AllocationType,
    SplitRule,
    SplitRuleStatus,
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def get_owned_split_rule(
    db: Session,
    rule_id: int,
    user_id: int,
) -> SplitRule:
    statement = select(SplitRule).where(
        SplitRule.id == rule_id,
        SplitRule.user_id == user_id,
        SplitRule.archived_at.is_(None),
    )

    rule = db.scalar(statement)

    if rule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Split rule not found.",
        )

    return rule


def get_destination(
    db: Session,
    *,
    destination_type: str,
    destination_id: int,
    user_id: int,
):
    if destination_type == "wallet":
        destination = db.scalar(
            select(Wallet).where(
                Wallet.id == destination_id,
                Wallet.user_id == user_id,
                Wallet.archived_at.is_(None),
            )
        )

    elif destination_type == "beneficiary":
        destination = db.scalar(
            select(Beneficiary).where(
                Beneficiary.id == destination_id,
                Beneficiary.user_id == user_id,
                Beneficiary.archived_at.is_(None),
            )
        )

    else:
        destination = None

    if destination is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Destination not found.",
        )

    return destination


def get_rule_destination(
    db: Session,
    rule: SplitRule,
):
    if rule.wallet_id is not None:
        destination = db.scalar(
            select(Wallet).where(
                Wallet.id == rule.wallet_id,
                Wallet.user_id == rule.user_id,
                Wallet.archived_at.is_(None),
            )
        )

        if destination is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The Wallet linked to this rule is unavailable.",
            )

        return {
            "type": "wallet",
            "id": destination.id,
            "name": destination.name,
            "category": destination.category.value,
        }

    if rule.beneficiary_id is not None:
        destination = db.scalar(
            select(Beneficiary).where(
                Beneficiary.id == rule.beneficiary_id,
                Beneficiary.user_id == rule.user_id,
                Beneficiary.archived_at.is_(None),
            )
        )

        if destination is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "The Beneficiary linked to this rule is unavailable."
                ),
            )

        return {
            "type": "beneficiary",
            "id": destination.id,
            "name": destination.name,
            "category": destination.category.value,
        }

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="The split rule has no valid destination.",
    )


def split_rule_response_data(
    db: Session,
    rule: SplitRule,
) -> dict:
    return {
        "id": rule.id,
        "name": rule.name,
        "destination": get_rule_destination(db, rule),
        "allocation_type": rule.allocation_type,
        "allocation_value": rule.allocation_value,
        "priority": rule.priority,
        "status": rule.status,
        "created_at": rule.created_at,
        "updated_at": rule.updated_at,
    }


def validate_allocation(
    allocation_type: AllocationType,
    allocation_value: Decimal,
) -> None:
    if allocation_value <= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Allocation value must be greater than zero.",
        )

    if (
        allocation_type == AllocationType.PERCENTAGE
        and allocation_value > Decimal("100")
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Percentage allocation cannot exceed 100.",
        )

    if (
        allocation_type == AllocationType.FIXED
        and allocation_value.as_tuple().exponent < -2
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Fixed amount can have at most two decimal places."
            ),
        )


def ensure_destination_has_no_rule(
    db: Session,
    *,
    destination_type: str,
    destination_id: int,
) -> None:
    if destination_type == "wallet":
        statement = select(SplitRule.id).where(
            SplitRule.wallet_id == destination_id,
            SplitRule.archived_at.is_(None),
        )
    else:
        statement = select(SplitRule.id).where(
            SplitRule.beneficiary_id == destination_id,
            SplitRule.archived_at.is_(None),
        )

    if db.scalar(statement) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This destination already has a split rule. "
                "Reconfigure its existing rule instead."
            ),
        )


def create_split_rule(
    db: Session,
    *,
    user_id: int,
    name: str,
    destination_type: str,
    destination_id: int,
    allocation_type: AllocationType,
    allocation_value: Decimal,
    priority: int,
) -> SplitRule:
    get_destination(
        db,
        destination_type=destination_type,
        destination_id=destination_id,
        user_id=user_id,
    )

    validate_allocation(allocation_type, allocation_value)

    ensure_destination_has_no_rule(
        db,
        destination_type=destination_type,
        destination_id=destination_id,
    )

    rule = SplitRule(
        user_id=user_id,
        name=name,
        wallet_id=(
            destination_id if destination_type == "wallet" else None
        ),
        beneficiary_id=(
            destination_id
            if destination_type == "beneficiary"
            else None
        ),
        allocation_type=allocation_type,
        allocation_value=allocation_value,
        priority=priority,
        status=SplitRuleStatus.DRAFT,
    )

    db.add(rule)

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "A split rule already exists for this destination."
            ),
        ) from exc

    db.refresh(rule)
    return rule


def update_split_rule(
    db: Session,
    rule: SplitRule,
    changes: dict,
) -> SplitRule:
    if rule.status == SplitRuleStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Pause this split rule before editing it."
            ),
        )

    if not changes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No update fields were provided.",
        )

    allocation_type = changes.get(
        "allocation_type",
        rule.allocation_type,
    )
    allocation_value = changes.get(
        "allocation_value",
        rule.allocation_value,
    )

    validate_allocation(allocation_type, allocation_value)

    for field, value in changes.items():
        setattr(rule, field, value)

    rule.updated_at = utc_now()

    db.commit()
    db.refresh(rule)

    return rule


def change_rule_status(
    db: Session,
    rule: SplitRule,
    new_status: SplitRuleStatus,
) -> SplitRule:
    allowed_transitions = {
        SplitRuleStatus.DRAFT: {SplitRuleStatus.ACTIVE},
        SplitRuleStatus.ACTIVE: {SplitRuleStatus.PAUSED},
        SplitRuleStatus.PAUSED: {SplitRuleStatus.ACTIVE},
    }

    if new_status not in allowed_transitions[rule.status]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot change a {rule.status.value} rule "
                f"to {new_status.value}."
            ),
        )

    rule.status = new_status
    rule.updated_at = utc_now()

    db.commit()
    db.refresh(rule)

    return rule


def archive_split_rule(
    db: Session,
    rule: SplitRule,
) -> None:
    if rule.status == SplitRuleStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Pause the split rule before archiving it.",
        )

    rule.archived_at = utc_now()
    rule.updated_at = utc_now()

    db.commit()

def ensure_destination_has_no_split_rule(
    db: Session,
    *,
    destination_type: str,
    destination_id: int,
) -> None:
    if destination_type == "wallet":
        statement = select(SplitRule.id).where(
            SplitRule.wallet_id == destination_id,
            SplitRule.archived_at.is_(None),
        )
    else:
        statement = select(SplitRule.id).where(
            SplitRule.beneficiary_id == destination_id,
            SplitRule.archived_at.is_(None),
        )

    if db.scalar(statement) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This destination has an existing split rule. "
                "Archive the split rule before archiving the destination."
            ),
        )