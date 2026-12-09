from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import require_eligibility
from app.models.destinations import Wallet
from app.models.user import User
from app.schemas.destinations import (
    WalletCreateRequest,
    WalletResponse,
    WalletUpdateRequest,
)
from app.services.destinations import (
    get_owned_wallet,
    wallet_response_data,
)
from app.services.eligibility import FinancialOperation
from app.services.split_rules import (
    ensure_destination_has_no_split_rule,
)

router = APIRouter(prefix="/wallets", tags=["Wallets"])


def utc_now():
    return datetime.now(timezone.utc)


@router.post(
    "",
    response_model=WalletResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_wallet(
    request: WalletCreateRequest,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.MANAGE_WALLETS)
    ),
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

    return wallet_response_data(wallet)


@router.get("", response_model=list[WalletResponse])
def list_wallets(
    current_user: User = Depends(
        require_eligibility(FinancialOperation.MANAGE_WALLETS)
    ),
    db: Session = Depends(get_db),
):
    statement = (
        select(Wallet)
        .where(
            Wallet.user_id == current_user.id,
            Wallet.archived_at.is_(None),
        )
        .order_by(Wallet.created_at.desc(), Wallet.id.desc())
    )

    wallets = db.scalars(statement).all()

    return [wallet_response_data(wallet) for wallet in wallets]


@router.get("/{wallet_id}", response_model=WalletResponse)
def get_wallet(
    wallet_id: int,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.MANAGE_WALLETS)
    ),
    db: Session = Depends(get_db),
):
    wallet = get_owned_wallet(
        db=db,
        wallet_id=wallet_id,
        user_id=current_user.id,
    )

    return wallet_response_data(wallet)


@router.patch("/{wallet_id}", response_model=WalletResponse)
def update_wallet(
    wallet_id: int,
    request: WalletUpdateRequest,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.MANAGE_WALLETS)
    ),
    db: Session = Depends(get_db),
):
    wallet = get_owned_wallet(
        db=db,
        wallet_id=wallet_id,
        user_id=current_user.id,
    )

    changes = request.model_dump(exclude_unset=True)

    if not changes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No update fields were provided.",
        )

    for field, value in changes.items():
        if field == "target_amount" and value is None:
            wallet.target_amount = None
        elif field == "description" and value is None:
            wallet.description = None
        elif value is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"{field} cannot be null.",
            )
        else:
            setattr(wallet, field, value)

    wallet.updated_at = utc_now()

    db.commit()
    db.refresh(wallet)

    return wallet_response_data(wallet)


@router.delete("/{wallet_id}", status_code=status.HTTP_200_OK)
def archive_wallet(
    wallet_id: int,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.MANAGE_WALLETS)
    ),
    db: Session = Depends(get_db),
):
    wallet = get_owned_wallet(
        db=db,
        wallet_id=wallet_id,
        user_id=current_user.id,
    )
    ensure_destination_has_no_split_rule(
    db,
    destination_type="wallet",
    destination_id=wallet.id,
)
    # The current release has no ledger, allocation or pending-payment
    # module. Once those modules exist, archival must first verify that
    # the Wallet has no balance and no pending transactions.
    wallet.archived_at = utc_now()
    wallet.updated_at = utc_now()

    db.commit()

    return {
        "message": "Wallet archived successfully.",
        "wallet_id": wallet.id,
    }
