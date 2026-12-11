from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import require_eligibility
from app.models.destinations import Wallet
from app.models.journal import (
    JournalTransaction,
    LedgerEntry,
    LedgerEntryDirection,
)
from app.models.ledger import LedgerAccount, LedgerAccountScope, LedgerAccountType
from app.models.user import User
from app.schemas.destinations import WalletCreateRequest, WalletResponse, WalletUpdateRequest
from app.services.destinations import get_owned_wallet, wallet_response_data
from app.services.eligibility import FinancialOperation
from app.services.financial_visibility import ensure_wallet_can_be_archived
from app.services.split_rules import ensure_destination_has_no_split_rule
from app.services.statements import create_account_statement_pdf
from app.services.product_analytics import record_product_event

router = APIRouter(prefix="/wallets", tags=["Wallets"])


def utc_now():
    return datetime.now(timezone.utc)


@router.post("", response_model=WalletResponse, status_code=status.HTTP_201_CREATED)
def create_wallet(
    request: WalletCreateRequest,
    current_user: User = Depends(require_eligibility(FinancialOperation.MANAGE_WALLETS)),
    db: Session = Depends(get_db),
):
    wallet = Wallet(
        user_id=current_user.id,
        name=request.name,
        category=request.category,
        target_amount=request.target_amount,
        description=request.description,
        currency_code="NGN",
    )
    db.add(wallet)
    db.commit()
    db.refresh(wallet)
    return wallet_response_data(db, wallet)


@router.get("", response_model=list[WalletResponse])
def list_wallets(
    current_user: User = Depends(require_eligibility(FinancialOperation.MANAGE_WALLETS)),
    db: Session = Depends(get_db),
):
    wallets = db.scalars(
        select(Wallet).where(
            Wallet.user_id == current_user.id,
            Wallet.archived_at.is_(None),
        ).order_by(Wallet.created_at.desc(), Wallet.id.desc())
    ).all()
    return [wallet_response_data(db, wallet) for wallet in wallets]


@router.get("/{wallet_id}", response_model=WalletResponse)
def get_wallet(
    wallet_id: int,
    current_user: User = Depends(require_eligibility(FinancialOperation.MANAGE_WALLETS)),
    db: Session = Depends(get_db),
):
    wallet = get_owned_wallet(db=db, wallet_id=wallet_id, user_id=current_user.id)
    return wallet_response_data(db, wallet)


@router.get("/{wallet_id}/transactions")
def get_wallet_transactions(
    wallet_id: int,
    limit: int = 30,
    offset: int = 0,
    current_user: User = Depends(require_eligibility(FinancialOperation.VIEW_DASHBOARD)),
    db: Session = Depends(get_db),
):
    if limit < 1 or limit > 100 or offset < 0:
        raise HTTPException(status_code=422, detail="Invalid pagination values.")
    wallet = get_owned_wallet(db=db, wallet_id=wallet_id, user_id=current_user.id)
    account = db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.wallet_id == wallet.id,
            LedgerAccount.user_id == current_user.id,
            LedgerAccount.scope == LedgerAccountScope.USER,
        )
    )
    if account is None:
        return []
    transactions = db.scalars(
        select(JournalTransaction)
        .join(LedgerEntry, LedgerEntry.journal_transaction_id == JournalTransaction.id)
        .where(
            JournalTransaction.user_id == current_user.id,
            LedgerEntry.ledger_account_id == account.id,
        )
        .distinct()
        .order_by(JournalTransaction.created_at.desc(), JournalTransaction.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return [
        {
            "id": tx.id,
            "transaction_reference": tx.transaction_reference,
            "transaction_type": tx.transaction_type.value,
            "status": tx.status.value,
            "currency_code": tx.currency_code,
            "amount_minor": int(
                db.scalar(
                    select(func.coalesce(func.sum(LedgerEntry.amount_minor), 0)).where(
                        LedgerEntry.journal_transaction_id == tx.id,
                        LedgerEntry.direction == LedgerEntryDirection.DEBIT,
                    )
                ) or 0
            ),
            "description": tx.description,
            "created_at": tx.created_at,
            "posted_at": tx.posted_at,
        }
        for tx in transactions
    ]


@router.patch("/{wallet_id}", response_model=WalletResponse)
def update_wallet(
    wallet_id: int,
    request: WalletUpdateRequest,
    current_user: User = Depends(require_eligibility(FinancialOperation.MANAGE_WALLETS)),
    db: Session = Depends(get_db),
):
    wallet = get_owned_wallet(db=db, wallet_id=wallet_id, user_id=current_user.id)
    changes = request.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="No update fields were provided.")
    for field, value in changes.items():
        if field == "target_amount" and value is None:
            wallet.target_amount = None
        elif field == "description" and value is None:
            wallet.description = None
        elif value is None:
            raise HTTPException(status_code=422, detail=f"{field} cannot be null.")
        else:
            setattr(wallet, field, value)
    wallet.updated_at = utc_now()
    db.commit()
    db.refresh(wallet)
    return wallet_response_data(db, wallet)


@router.delete("/{wallet_id}", status_code=status.HTTP_200_OK)
def archive_wallet(
    wallet_id: int,
    current_user: User = Depends(require_eligibility(FinancialOperation.MANAGE_WALLETS)),
    db: Session = Depends(get_db),
):
    wallet = get_owned_wallet(db=db, wallet_id=wallet_id, user_id=current_user.id)
    ensure_destination_has_no_split_rule(
        db,
        destination_type="wallet",
        destination_id=wallet.id,
    )
    ensure_wallet_can_be_archived(db, wallet)
    wallet.archived_at = utc_now()
    wallet.updated_at = utc_now()
    db.commit()
    return {"message": "Wallet archived successfully.", "wallet_id": wallet.id}


@router.get("/{wallet_id}/statement.pdf")
def download_wallet_statement(
    wallet_id: int,
    start_date: date = Query(...),
    end_date: date = Query(...),
    current_user: User = Depends(
        require_eligibility(FinancialOperation.VIEW_DASHBOARD)
    ),
    db: Session = Depends(get_db),
):
    """Download a PDF statement for one Wallet owned by the current user."""
    wallet = get_owned_wallet(
        db=db,
        wallet_id=wallet_id,
        user_id=current_user.id,
    )
    ledger_account = db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.wallet_id == wallet.id,
            LedgerAccount.user_id == current_user.id,
            LedgerAccount.scope == LedgerAccountScope.USER,
            LedgerAccount.account_type == LedgerAccountType.CUSTOMER_WALLET,
        )
    )
    if ledger_account is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Wallet ledger account is not initialized.",
        )

    pdf_content = create_account_statement_pdf(
        db,
        ledger_account,
        start_date=start_date,
        end_date=end_date,
    )
    filename = (
        f"paysplit-wallet-{wallet.id}-statement-{start_date.isoformat()}-"
        f"{end_date.isoformat()}.pdf"
    )
    record_product_event(
        db,
        event_name="statement_delivery_attempt",
        user_id=current_user.id,
        entity_type="wallet_statement",
        entity_id=wallet.id,
        properties={"outcome": "success"},
    )
    db.commit()
    return StreamingResponse(
        iter([pdf_content]),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
