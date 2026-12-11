"""enforce ledger account ownership

Revision ID: 73ec15ef8954
Revises: 99dbd2dec8bc
"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "73ec15ef8954"
down_revision: Union[str, Sequence[str], None] = "99dbd2dec8bc"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # First create the referenced composite unique constraints.
    op.create_unique_constraint(
        "uq_wallets_id_user_id",
        "wallets",
        ["id", "user_id"],
    )

    op.create_unique_constraint(
        "uq_salary_accounts_id_user_id",
        "salary_accounts",
        ["id", "user_id"],
    )

    # Then create foreign keys referencing those constraints.
    op.create_foreign_key(
        "fk_ledger_accounts_wallet_owner",
        "ledger_accounts",
        "wallets",
        ["wallet_id", "user_id"],
        ["id", "user_id"],
        ondelete="RESTRICT",
    )

    op.create_foreign_key(
        "fk_ledger_accounts_salary_owner",
        "ledger_accounts",
        "salary_accounts",
        ["salary_account_id", "user_id"],
        ["id", "user_id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    # Drop foreign keys before dropping their referenced constraints.
    op.drop_constraint(
        "fk_ledger_accounts_salary_owner",
        "ledger_accounts",
        type_="foreignkey",
    )

    op.drop_constraint(
        "fk_ledger_accounts_wallet_owner",
        "ledger_accounts",
        type_="foreignkey",
    )

    op.drop_constraint(
        "uq_salary_accounts_id_user_id",
        "salary_accounts",
        type_="unique",
    )

    op.drop_constraint(
        "uq_wallets_id_user_id",
        "wallets",
        type_="unique",
    )