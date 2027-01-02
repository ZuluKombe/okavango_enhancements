"""Pure reconciliation target for a cross-company employee loan funding event.

Not a posting API. The native Loan Disbursement and approved funding voucher
must generate the actual GL. Never post these targets as additional GL rows.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Tuple


@dataclass(frozen=True)
class Ledger:
    name: str
    company: str
    root_type: str
    account_type: str
    currency: str
    is_group: bool = False
    disabled: bool = False


@dataclass(frozen=True)
class ExpectedMovement:
    company: str
    account: str
    debit: Decimal
    credit: Decimal


def expected_movements(*, loan_company: str, funding_company: str,
                       currency: str, amount: str,
                       loan_receivable: Ledger, due_to: Ledger,
                       due_from: Ledger, bank: Ledger) -> Tuple[ExpectedMovement, ...]:
    """Validate mappings and calculate net expected GL after confirmed funding.
    
    Account metadata must be retrieved server-side from trusted ERP records.
    """
    if not loan_company or not funding_company or loan_company == funding_company:
        raise ValueError("Distinct owning and funding companies required")
    if currency != "ZMW":
        raise ValueError("V1 supports ZMW only")
    try:
        value = Decimal(str(amount))
        if not value.is_finite() or value <= 0 or value != value.quantize(Decimal("0.01")):
            raise ValueError("Positive amount at currency precision required")
    except (InvalidOperation, TypeError):
        raise ValueError("Invalid amount") from None
    ledgers = (loan_receivable, due_to, due_from, bank)
    if len({a.name for a in ledgers}) != len(ledgers):
        raise ValueError("Distinct account mappings required")
    for account, company, root in (
        (loan_receivable, loan_company, "Asset"),
        (due_to, loan_company, "Liability"),
        (due_from, funding_company, "Asset"),
        (bank, funding_company, "Asset"),
    ):
        if (not account.name or account.company != company or account.root_type != root
                or account.currency != currency or account.is_group or account.disabled):
            raise ValueError("Invalid company, account classification, or currency")
    if bank.account_type not in ("Bank", "Cash"):
        raise ValueError("Funding account must be a bank or cash ledger")
    if any(a.account_type in ("Bank", "Cash") for a in ledgers[:3]):
        raise ValueError("Loan and intercompany mappings cannot be bank or cash ledgers")
    zero = Decimal("0.00")
    return (
        ExpectedMovement(loan_company, loan_receivable.name, value, zero),
        ExpectedMovement(loan_company, due_to.name, zero, value),
        ExpectedMovement(funding_company, due_from.name, value, zero),
        ExpectedMovement(funding_company, bank.name, zero, value),
    )
