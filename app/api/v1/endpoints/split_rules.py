from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import require_eligibility
from app.models.user import User
from app.models.split_rule import (
    SplitRule,
    SplitRuleStatus,
)
from app.schemas.split_rules import (
    SplitRuleCreateRequest,
    SplitRuleResponse,
    SplitRuleStatusResponse,
    SplitRuleUpdateRequest,
)
from app.services.eligibility import FinancialOperation
from app.services.split_rules import (
    archive_split_rule,
    change_rule_status,
    create_split_rule,
    get_owned_split_rule,
    split_rule_response_data,
    update_split_rule,
)


router = APIRouter(
    prefix="/split-rules",
    tags=["Split Rules"],
)


@router.post(
    "",
    response_model=SplitRuleResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_rule(
    request: SplitRuleCreateRequest,
    current_user: User = Depends(
        require_eligibility(
            FinancialOperation.MANAGE_DRAFT_SPLIT_RULES
        )
    ),
    db: Session = Depends(get_db),
):
    rule = create_split_rule(
        db=db,
        user_id=current_user.id,
        name=request.name,
        destination_type=request.destination_type,
        destination_id=request.destination_id,
        allocation_type=request.allocation_type,
        allocation_value=request.allocation_value,
        priority=request.priority,
    )

    return split_rule_response_data(db, rule)


@router.get("", response_model=list[SplitRuleResponse])
def list_rules(
    rule_status: SplitRuleStatus | None = Query(
        default=None,
        alias="status",
    ),
    current_user: User = Depends(
        require_eligibility(
            FinancialOperation.MANAGE_DRAFT_SPLIT_RULES
        )
    ),
    db: Session = Depends(get_db),
):
    statement = select(SplitRule).where(
        SplitRule.user_id == current_user.id,
        SplitRule.archived_at.is_(None),
    )

    if rule_status is not None:
        statement = statement.where(
            SplitRule.status == rule_status
        )

    statement = statement.order_by(
        SplitRule.priority.asc(),
        SplitRule.created_at.asc(),
        SplitRule.id.asc(),
    )

    rules = db.scalars(statement).all()

    return [
        split_rule_response_data(db, rule)
        for rule in rules
    ]


@router.get(
    "/{rule_id}",
    response_model=SplitRuleResponse,
)
def get_rule(
    rule_id: int,
    current_user: User = Depends(
        require_eligibility(
            FinancialOperation.MANAGE_DRAFT_SPLIT_RULES
        )
    ),
    db: Session = Depends(get_db),
):
    rule = get_owned_split_rule(
        db=db,
        rule_id=rule_id,
        user_id=current_user.id,
    )

    return split_rule_response_data(db, rule)


@router.patch(
    "/{rule_id}",
    response_model=SplitRuleResponse,
)
def update_rule(
    rule_id: int,
    request: SplitRuleUpdateRequest,
    current_user: User = Depends(
        require_eligibility(
            FinancialOperation.MANAGE_DRAFT_SPLIT_RULES
        )
    ),
    db: Session = Depends(get_db),
):
    rule = get_owned_split_rule(
        db=db,
        rule_id=rule_id,
        user_id=current_user.id,
    )

    changes = request.model_dump(exclude_unset=True)

    # Explicit null values are not valid for these optional
    # update fields. Omitted fields remain unchanged.
    for field, value in changes.items():
        if value is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"{field} cannot be null.",
            )

    rule = update_split_rule(
        db=db,
        rule=rule,
        changes=changes,
    )

    return split_rule_response_data(db, rule)


@router.post(
    "/{rule_id}/activate",
    response_model=SplitRuleStatusResponse,
)
def activate_rule(
    rule_id: int,
    current_user: User = Depends(
        require_eligibility(
            FinancialOperation.ACTIVATE_SPLIT_RULES
        )
    ),
    db: Session = Depends(get_db),
):
    rule = get_owned_split_rule(
        db=db,
        rule_id=rule_id,
        user_id=current_user.id,
    )

    rule = change_rule_status(
        db=db,
        rule=rule,
        new_status=SplitRuleStatus.ACTIVE,
    )

    return {
        "message": (
            "Split rule activated. It is configured for future "
            "execution, but no funds have been moved."
        ),
        "rule": split_rule_response_data(db, rule),
    }


@router.post(
    "/{rule_id}/pause",
    response_model=SplitRuleStatusResponse,
)
def pause_rule(
    rule_id: int,
    current_user: User = Depends(
        require_eligibility(
            FinancialOperation.MANAGE_DRAFT_SPLIT_RULES
        )
    ),
    db: Session = Depends(get_db),
):
    rule = get_owned_split_rule(
        db=db,
        rule_id=rule_id,
        user_id=current_user.id,
    )

    rule = change_rule_status(
        db=db,
        rule=rule,
        new_status=SplitRuleStatus.PAUSED,
    )

    return {
        "message": "Split rule paused.",
        "rule": split_rule_response_data(db, rule),
    }


@router.post(
    "/{rule_id}/resume",
    response_model=SplitRuleStatusResponse,
)
def resume_rule(
    rule_id: int,
    current_user: User = Depends(
        require_eligibility(
            FinancialOperation.ACTIVATE_SPLIT_RULES
        )
    ),
    db: Session = Depends(get_db),
):
    rule = get_owned_split_rule(
        db=db,
        rule_id=rule_id,
        user_id=current_user.id,
    )

    rule = change_rule_status(
        db=db,
        rule=rule,
        new_status=SplitRuleStatus.ACTIVE,
    )

    return {
        "message": (
            "Split rule resumed. It is configured for future "
            "execution, but no funds have been moved."
        ),
        "rule": split_rule_response_data(db, rule),
    }


@router.delete(
    "/{rule_id}",
    status_code=status.HTTP_200_OK,
)
def archive_rule(
    rule_id: int,
    current_user: User = Depends(
        require_eligibility(
            FinancialOperation.MANAGE_DRAFT_SPLIT_RULES
        )
    ),
    db: Session = Depends(get_db),
):
    rule = get_owned_split_rule(
        db=db,
        rule_id=rule_id,
        user_id=current_user.id,
    )

    archive_split_rule(db, rule)

    return {
        "message": "Split rule archived successfully.",
        "rule_id": rule.id,
    }