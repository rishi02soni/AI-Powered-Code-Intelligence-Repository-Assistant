from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from meridian.models.order import Order, OrderLine
from meridian.services.inventory import reserve_stock
from meridian.services.payments import PaymentGateway, authorize_payment


def create_order(
    db: Session,
    gateway: PaymentGateway,
    *,
    customer_id: str,
    request_id: str,
    quantities: Mapping[str, int],
    payment_token: str,
) -> Order:
    """Reserve inventory and persist an authorized order for a customer."""
    if not quantities or any(quantity <= 0 for quantity in quantities.values()):
        raise ValueError("Add at least one item with a positive quantity")

    with db.begin():
        previous_order = db.scalar(
            select(Order).where(Order.customer_id == customer_id, Order.request_id == request_id)
        )
        if previous_order is not None:
            return previous_order

        prices = reserve_stock(db, quantities)
        total_cents = sum(prices[sku] * quantity for sku, quantity in quantities.items())
        payment_reference = authorize_payment(
            gateway,
            amount_cents=total_cents,
            payment_token=payment_token,
            request_id=f"{customer_id}:{request_id}",
        )

        order = Order(
            customer_id=customer_id,
            request_id=request_id,
            payment_reference=payment_reference,
            total_cents=total_cents,
            lines=[
                OrderLine(sku=sku, quantity=quantity, unit_price_cents=prices[sku])
                for sku, quantity in quantities.items()
            ],
        )
        db.add(order)
        db.flush()

    return order
