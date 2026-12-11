from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from fastapi import HTTPException, status
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    LedgerEntry,
    LedgerEntryDirection,
)
from app.models.ledger import LedgerAccount, LedgerAccountScope, LedgerNormalBalance


MAX_STATEMENT_DAYS = 366
MAX_STATEMENT_ROWS = 10000


def _utc_start(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=timezone.utc)


def _money(amount_minor: int, currency_code: str) -> str:
    amount = Decimal(amount_minor) / Decimal("100")
    return f"{currency_code} {amount:,.2f}"


def _account_effect_expression(account: LedgerAccount):
    increase_direction = (
        LedgerEntryDirection.CREDIT
        if account.normal_balance == LedgerNormalBalance.CREDIT
        else LedgerEntryDirection.DEBIT
    )
    return case(
        (LedgerEntry.direction == increase_direction, LedgerEntry.amount_minor),
        else_=-LedgerEntry.amount_minor,
    )


def get_statement_data(
    db: Session,
    account: LedgerAccount,
    *,
    start_date: date,
    end_date: date,
) -> dict:
    """Build an account-specific statement from posted ledger entries only."""
    if account.scope != LedgerAccountScope.USER or account.user_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User financial account not found.",
        )
    if start_date > end_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="start_date must not be later than end_date.",
        )
    if (end_date - start_date).days + 1 > MAX_STATEMENT_DAYS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Statement period cannot exceed {MAX_STATEMENT_DAYS} days.",
        )

    start_at = _utc_start(start_date)
    end_before = _utc_start(end_date + timedelta(days=1))

    opening_balance = db.scalar(
        select(func.coalesce(func.sum(_account_effect_expression(account)), 0))
        .select_from(LedgerEntry)
        .join(
            JournalTransaction,
            JournalTransaction.id == LedgerEntry.journal_transaction_id,
        )
        .where(
            LedgerEntry.ledger_account_id == account.id,
            JournalTransaction.user_id == account.user_id,
            JournalTransaction.status == JournalTransactionStatus.POSTED,
            JournalTransaction.posted_at.is_not(None),
            JournalTransaction.posted_at < start_at,
        )
    )
    running_balance = int(opening_balance or 0)

    rows = db.execute(
        select(
            JournalTransaction.id,
            JournalTransaction.transaction_reference,
            JournalTransaction.transaction_type,
            JournalTransaction.description,
            JournalTransaction.posted_at,
            func.coalesce(
                func.sum(
                    case(
                        (LedgerEntry.direction == LedgerEntryDirection.DEBIT,
                         LedgerEntry.amount_minor),
                        else_=0,
                    )
                ),
                0,
            ).label("debit_minor"),
            func.coalesce(
                func.sum(
                    case(
                        (LedgerEntry.direction == LedgerEntryDirection.CREDIT,
                         LedgerEntry.amount_minor),
                        else_=0,
                    )
                ),
                0,
            ).label("credit_minor"),
        )
        .select_from(LedgerEntry)
        .join(
            JournalTransaction,
            JournalTransaction.id == LedgerEntry.journal_transaction_id,
        )
        .where(
            LedgerEntry.ledger_account_id == account.id,
            JournalTransaction.user_id == account.user_id,
            JournalTransaction.status == JournalTransactionStatus.POSTED,
            JournalTransaction.posted_at.is_not(None),
            JournalTransaction.posted_at >= start_at,
            JournalTransaction.posted_at < end_before,
        )
        .group_by(
            JournalTransaction.id,
            JournalTransaction.transaction_reference,
            JournalTransaction.transaction_type,
            JournalTransaction.description,
            JournalTransaction.posted_at,
        )
        .order_by(JournalTransaction.posted_at.asc(), JournalTransaction.id.asc())
        .limit(MAX_STATEMENT_ROWS + 1)
    ).all()

    if len(rows) > MAX_STATEMENT_ROWS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Statement contains too many transactions. Use a shorter date range.",
        )

    statement_rows = []
    total_debits = 0
    total_credits = 0

    for row in rows:
        debit_minor = int(row.debit_minor or 0)
        credit_minor = int(row.credit_minor or 0)
        total_debits += debit_minor
        total_credits += credit_minor

        if account.normal_balance == LedgerNormalBalance.CREDIT:
            running_balance += credit_minor - debit_minor
        else:
            running_balance += debit_minor - credit_minor

        statement_rows.append({
            "transaction_reference": row.transaction_reference,
            "transaction_type": row.transaction_type.value,
            "description": row.description or "",
            "posted_at": row.posted_at,
            "debit_minor": debit_minor,
            "credit_minor": credit_minor,
            "balance_minor": running_balance,
        })

    return {
        "account_name": account.name,
        "account_type": account.account_type.value,
        "currency_code": account.currency_code,
        "start_date": start_date,
        "end_date": end_date,
        "opening_balance_minor": int(opening_balance or 0),
        "total_debits_minor": total_debits,
        "total_credits_minor": total_credits,
        "closing_balance_minor": running_balance,
        "transaction_count": len(statement_rows),
        "rows": statement_rows,
    }


def render_statement_pdf(statement: dict) -> bytes:
    """Render a statement dictionary as a downloadable PDF document."""
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        rightMargin=14 * mm,
        leftMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title="PaySplit Account Statement",
        author="PaySplit",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "StatementTitle",
        parent=styles["Title"],
        alignment=TA_LEFT,
        fontSize=18,
        leading=22,
        spaceAfter=4,
    )
    small_style = ParagraphStyle(
        "StatementSmall",
        parent=styles["Normal"],
        fontSize=8,
        leading=10,
    )
    story = [
        Paragraph("PaySplit Account Statement", title_style),
        Paragraph(escape(statement["account_name"]), styles["Heading2"]),
        Paragraph(
            f"Period: {statement['start_date'].isoformat()} to "
            f"{statement['end_date'].isoformat()} (UTC)",
            small_style,
        ),
        Paragraph(
            f"Account type: {escape(statement['account_type'])} "
            f"&nbsp;&nbsp; Currency: {escape(statement['currency_code'])}",
            small_style,
        ),
        Spacer(1, 7 * mm),
    ]

    summary_data = [
        ["Opening balance", "Total debits", "Total credits", "Closing balance"],
        [
            _money(statement["opening_balance_minor"], statement["currency_code"]),
            _money(statement["total_debits_minor"], statement["currency_code"]),
            _money(statement["total_credits_minor"], statement["currency_code"]),
            _money(statement["closing_balance_minor"], statement["currency_code"]),
        ],
    ]
    summary = Table(summary_data, colWidths=[64 * mm] * 4)
    summary.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EAF0F7")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#263445")),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("ALIGN", (0, 0), (-1, -1), "LEFT"),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    story.extend([summary, Spacer(1, 7 * mm)])

    table_data = [[
        "Date (UTC)",
        "Reference",
        "Type",
        "Description",
        "Debit",
        "Credit",
        "Balance",
    ]]
    for row in statement["rows"]:
        table_data.append([
            row["posted_at"].strftime("%Y-%m-%d %H:%M"),
            Paragraph(escape(row["transaction_reference"]), small_style),
            Paragraph(escape(row["transaction_type"]), small_style),
            Paragraph(escape(row["description"]), small_style),
            _money(row["debit_minor"], statement["currency_code"])
            if row["debit_minor"] else "—",
            _money(row["credit_minor"], statement["currency_code"])
            if row["credit_minor"] else "—",
            _money(row["balance_minor"], statement["currency_code"]),
        ])

    if len(table_data) == 1:
        table_data.append(["—", "—", "—", "No posted transactions in this period.", "—", "—", "—"])

    transactions = Table(
        table_data,
        repeatRows=1,
        colWidths=[29 * mm, 38 * mm, 35 * mm, 69 * mm, 31 * mm, 31 * mm, 34 * mm],
    )
    transactions.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F3A5F")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#D5DDE7")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7F9FC")]),
        ("ALIGN", (4, 1), (-1, -1), "RIGHT"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.extend([
        transactions,
        Spacer(1, 5 * mm),
        Paragraph(
            f"Transactions: {statement['transaction_count']}. "
            "This statement is generated from posted ledger entries. "
            "Pending and failed transactions are excluded.",
            small_style,
        ),
        Paragraph(
            f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}",
            small_style,
        ),
    ])
    document.build(story)
    return buffer.getvalue()


def create_account_statement_pdf(
    db: Session,
    account: LedgerAccount,
    *,
    start_date: date,
    end_date: date,
) -> bytes:
    return render_statement_pdf(
        get_statement_data(
            db,
            account,
            start_date=start_date,
            end_date=end_date,
        )
    )
