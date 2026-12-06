from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class PaymentAuthorization:
    reference: str
    approved: bool


class PaymentGateway(Protocol):
    def authorize(
        self, *, amount_cents: int, payment_token: str, idempotency_key: str
    ) -> PaymentAuthorization: ...


class PaymentDeclined(ValueError):
    """The provider did not authorize the charge."""


def authorize_payment(
    gateway: PaymentGateway,
    *,
    amount_cents: int,
    payment_token: str,
    request_id: str,
) -> str:
    response = gateway.authorize(
        amount_cents=amount_cents,
        payment_token=payment_token,
        idempotency_key=request_id,
    )
    if not response.approved:
        raise PaymentDeclined("Payment authorization was declined")
    return response.reference
