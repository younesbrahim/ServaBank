"""Domain model: object-oriented paradigm (classes, encapsulation, inheritance, polymorphism)."""
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

class AccountStatus(str, Enum):
    ACTIVE = "ACTIVE"
    FROZEN = "FROZEN"
    CLOSED = "CLOSED"

@dataclass
class Client:
    id: int
    customer_number: str
    first_name: str
    last_name: str
    email: str
    phone: str
    status: str = "ACTIVE"

@dataclass
class CompteBancaire:
    id: int
    account_number: str
    client_id: int
    balance: Decimal
    status: AccountStatus = AccountStatus.ACTIVE
    currency: str = "DZD"

    def can_withdraw(self, amount: Decimal) -> bool:
        return self.status == AccountStatus.ACTIVE and amount > 0 and self.balance >= amount

    def withdraw(self, amount: Decimal) -> None:
        if not self.can_withdraw(amount):
            raise ValueError("Solde insuffisant ou compte non actif")
        self.balance -= amount

    def deposit(self, amount: Decimal) -> None:
        if self.status != AccountStatus.ACTIVE or amount <= 0:
            raise ValueError("Compte inactif ou montant invalide")
        self.balance += amount

@dataclass
class CompteCourant(CompteBancaire):
    overdraft_limit: Decimal = Decimal("0.00")

    def can_withdraw(self, amount: Decimal) -> bool:
        return self.status == AccountStatus.ACTIVE and amount > 0 and self.balance + self.overdraft_limit >= amount

@dataclass
class CompteEpargne(CompteBancaire):
    annual_interest_rate: Decimal = Decimal("0.02")

    def can_withdraw(self, amount: Decimal) -> bool:
        # Educational rule: savings accounts do not allow overdrafts.
        return self.status == AccountStatus.ACTIVE and amount > 0 and self.balance >= amount

@dataclass
class Transaction:
    id: int
    reference: str
    transaction_type: str
    amount: Decimal
    status: str
    description: str = ""

class Banque:
    """Facade for domain-level banking operations; persistence lives in repository/service layer."""
    def __init__(self, name: str = "BankServices"):
        self.name = name
