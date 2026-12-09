from datetime import datetime

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    status,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import require_eligibility
from app.models.split_execution import (
    SplitExecution,
    SplitExecutionType,
    SplitExecutionStatus,
)
from app.models.user import User
from app.schemas.split_executions import (
    SplitExecutionListItem,
    SplitExecutionPreviewResponse,
    SplitExecutionRequest,
    SplitExecutionResponse,
)
from app.services.eligibility import FinancialOperation
from app.services.split_execution import (
    execute_split_for_salary_receipt,
    execution_response_data,
    preview_split_for_salary_receipt,
)


router = APIRouter(
    prefix="/split-executions",
    tags=["Split Executions"],
)


@router.get(
    "/preview/{receipt_id}",
    response_model=SplitExecutionPreviewResponse,
)
def preview_execution(
    receipt_id: int,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.EXECUTE_SPLIT)
    ),
    db: Session = Depends(get_db),
):
    return preview_split_for_salary_receipt(
        db,
        receipt_id=receipt_id,
        user_id=current_user.id,
    )


@router.post(
    "/run-now",
    response_model=SplitExecutionResponse,
    status_code=status.HTTP_201_CREATED,
)
def run_split_now(
    request: SplitExecutionRequest,
    idempotency_key: str = Header(
        ...,
        alias="Idempotency-Key",
        min_length=16,
        max_length=128,
    ),
    current_user: User = Depends(
        require_eligibility(FinancialOperation.EXECUTE_SPLIT)
    ),
    db: Session = Depends(get_db),
):
    try:
        execution = execute_split_for_salary_receipt(
            db,
            receipt_id=request.salary_receipt_transaction_id,
            user_id=current_user.id,
            execution_type=SplitExecutionType.MANUAL,
            idempotency_key=idempotency_key,
        )
        db.commit()
        db.refresh(execution)

    except Exception:
        db.rollback()
        raise

    return execution_response_data(db, execution)


@router.get(
    "",
    response_model=list[SplitExecutionListItem],
)
def list_executions(
    execution_type: SplitExecutionType | None = Query(default=None),
    execution_status: SplitExecutionStatus | None = Query(default=None, alias="status"),
    from_date: datetime | None = Query(default=None),
    to_date: datetime | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(
        require_eligibility(FinancialOperation.VIEW_DASHBOARD)
    ),
    db: Session = Depends(get_db),
):
    statement = select(SplitExecution).where(
        SplitExecution.user_id == current_user.id
    )

    if execution_type is not None:
        statement = statement.where(
            SplitExecution.execution_type == execution_type
        )

    if execution_status is not None:
        statement = statement.where(
            SplitExecution.status == execution_status
        )

    if from_date is not None and to_date is not None and from_date > to_date:
        raise HTTPException(
            status_code=422,
            detail="from_date must not be later than to_date.",
        )

    if from_date is not None:
        statement = statement.where(SplitExecution.created_at >= from_date)

    if to_date is not None:
        statement = statement.where(SplitExecution.created_at <= to_date)

    statement = (
        statement
        .order_by(SplitExecution.created_at.desc(), SplitExecution.id.desc())
        .limit(limit)
        .offset(offset)
    )

    return db.scalars(statement).all()


@router.get(
    "/{execution_id}",
    response_model=SplitExecutionResponse,
)
def get_execution(
    execution_id: int,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.VIEW_DASHBOARD)
    ),
    db: Session = Depends(get_db),
):
    execution = db.scalar(
        select(SplitExecution).where(
            SplitExecution.id == execution_id,
            SplitExecution.user_id == current_user.id,
        )
    )

    if execution is None:
        raise HTTPException(
            status_code=404,
            detail="Split execution not found.",
        )

    return execution_response_data(db, execution)