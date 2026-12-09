from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.encryption import mask_account_number
from app.models.destinations import Beneficiary, Wallet


def get_owned_wallet(
    db: Session,
    wallet_id: int,
    user_id: int,
) -> Wallet:
    statement = select(Wallet).where(
        Wallet.id == wallet_id,
        Wallet.user_id == user_id,
        Wallet.archived_at.is_(None),
    )

    wallet = db.scalar(statement)

    if wallet is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Wallet not found.",
        )

    return wallet


def get_owned_beneficiary(
    db: Session,
    beneficiary_id: int,
    user_id: int,
) -> Beneficiary:
    statement = select(Beneficiary).where(
        Beneficiary.id == beneficiary_id,
        Beneficiary.user_id == user_id,
        Beneficiary.archived_at.is_(None),
    )

    beneficiary = db.scalar(statement)

    if beneficiary is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Beneficiary not found.",
        )

    return beneficiary


def wallet_response_data(wallet: Wallet) -> dict:
    return {
        "id": wallet.id,
        "name": wallet.name,
        "category": wallet.category,
        "description": wallet.description,
        "target_amount": wallet.target_amount,
        "currency_code": wallet.currency_code,
        "created_at": wallet.created_at,
        "updated_at": wallet.updated_at,
        "balance": None,
        "balance_status": "ledger_not_integrated",
        "target_progress": None,
        "split_rule_status": "not_integrated",
    }


def beneficiary_response_data(beneficiary: Beneficiary) -> dict:
    return {
        "id": beneficiary.id,
        "name": beneficiary.name,
        "category": beneficiary.category,
        "bank_name": beneficiary.bank_name,
        "account_number_masked": mask_account_number(
            beneficiary.account_number_last4
        ),
        "account_name": beneficiary.account_name,
        "account_name_source": beneficiary.account_name_source,
        "narration": beneficiary.narration,
        "account_validation_status": (
            beneficiary.account_validation_status
        ),
        "created_at": beneficiary.created_at,
        "updated_at": beneficiary.updated_at,
        "split_rule_status": "not_integrated",
        "transfer_history_status": "not_integrated",
    }
