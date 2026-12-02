"""Procedural and functional paradigms: reusable procedures and pure transformations."""
from decimal import Decimal
from functools import reduce
from typing import Iterable

CENT = Decimal("0.01")

def verifierMontant(montant: Decimal) -> bool:
    # Decimal accepts NaN and Infinity; neither is a valid financial amount.
    return montant.is_finite() and montant > 0 and montant == montant.quantize(CENT)

def calculerSolde(solde_initial: Decimal, operations: Iterable[dict]) -> Decimal:
    # Functional reduce: compute a balance without mutating the input collection.
    return reduce(lambda total, op: total + Decimal(str(op["signed_amount"])), operations, solde_initial)

def effectuerDepot(solde: Decimal, montant: Decimal) -> Decimal:
    if not verifierMontant(montant):
        raise ValueError("Le montant doit être positif et avoir au plus deux décimales")
    return solde + montant

def effectuerRetrait(solde: Decimal, montant: Decimal) -> Decimal:
    if not verifierMontant(montant):
        raise ValueError("Montant invalide")
    if montant > solde:
        raise ValueError("Solde insuffisant")
    return solde - montant

def calculerTotalOperations(operations: Iterable[dict], transaction_type: str | None = None) -> Decimal:
    # filter + map + reduce are deliberately demonstrated for the TP.
    selected = filter(lambda op: transaction_type is None or op["type"] == transaction_type, operations)
    amounts = map(lambda op: Decimal(str(op["amount"])), selected)
    return reduce(lambda a, b: a + b, amounts, Decimal("0.00"))
