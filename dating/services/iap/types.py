"""Store-neutral shapes the Apple and Google verifiers return."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal


class VerificationFailed(Exception):
    """The store says this purchase is not valid for us. Final: retrying won't help.

    `code` is a short machine reason shown to admins and the app.
    """

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code


class StoreUnavailable(Exception):
    """The store could not be asked right now (network, outage, missing config).

    Not final: the app keeps the transaction unfinished and tries again later.
    """


@dataclass(frozen=True)
class VerifiedPurchase:
    """One store transaction as the store reports it, after verification.

    Built only from data the server fetched from the store or whose
    signature it checked. Nothing here comes from the app's say-so.
    """

    store: str  # "apple" | "google"
    product_id: str
    transaction_id: str  # Apple transactionId / Google orderId ("" while pending)
    original_transaction_id: str
    environment: str  # "production" | "sandbox"
    state: str  # "purchased" | "pending" | "cancelled" | "refunded"
    purchased_at: datetime | None
    quantity: int = 1
    account_token: str | None = None
    purchase_token: str = ""  # Google only
    price_amount: Decimal | None = None
    currency: str = ""
    refunded_at: datetime | None = None
    # Google: the server still has to consume / acknowledge it.
    needs_consume: bool = False
    raw: dict = field(default_factory=dict, compare=False, repr=False)


@dataclass(frozen=True)
class SubscriptionState:
    """The current state of one store subscription, read fresh from the store."""

    store: str
    product_id: str
    original_transaction_id: str  # Apple originalTransactionId / Google purchase token
    latest_transaction_id: str
    environment: str
    active: bool
    expires_at: datetime | None
    auto_renew: bool
    billing_issue: bool
    revoked: bool
    account_token: str | None = None
    # Google: the token this purchase replaced (upgrade / downgrade / resubscribe).
    replaces_original_transaction_id: str = ""
    purchased_at: datetime | None = None
    price_amount: Decimal | None = None
    currency: str = ""
    needs_acknowledge: bool = False
    pending: bool = False
    raw: dict = field(default_factory=dict, compare=False, repr=False)
