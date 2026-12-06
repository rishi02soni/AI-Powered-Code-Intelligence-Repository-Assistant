from unittest.mock import Mock

import pytest

from meridian.services.payments import (
    PaymentAuthorization,
    PaymentDeclined,
    authorize_payment,
)


def test_authorization_uses_request_id_as_gateway_key() -> None:
    gateway = Mock()
    gateway.authorize.return_value = PaymentAuthorization(reference="ref-1", approved=True)

    reference = authorize_payment(
        gateway, amount_cents=4200, payment_token="fixture", request_id="customer-1:order-1"
    )

    assert reference == "ref-1"
    gateway.authorize.assert_called_once_with(
        amount_cents=4200, payment_token="fixture", idempotency_key="customer-1:order-1"
    )


def test_declined_authorization_raises() -> None:
    gateway = Mock()
    gateway.authorize.return_value = PaymentAuthorization(reference="", approved=False)

    with pytest.raises(PaymentDeclined):
        authorize_payment(gateway, amount_cents=4200, payment_token="fixture", request_id="order-2")
