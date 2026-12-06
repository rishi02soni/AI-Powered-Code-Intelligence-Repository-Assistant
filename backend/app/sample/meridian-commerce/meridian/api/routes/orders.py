from collections import Counter
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from meridian.api.routes.auth import current_customer
from meridian.db.session import get_session
from meridian.services.inventory import InsufficientStock
from meridian.services.orders import create_order
from meridian.services.payments import PaymentDeclined, PaymentGateway

router = APIRouter(prefix="/orders", tags=["orders"])


class OrderItem(BaseModel):
    sku: str = Field(min_length=1, max_length=40)
    quantity: int = Field(gt=0, le=100)


class OrderRequest(BaseModel):
    items: list[OrderItem] = Field(min_length=1, max_length=30)
    payment_token: str = Field(min_length=1, max_length=200)


class OrderResponse(BaseModel):
    id: str
    total_cents: int


def get_gateway(request: Request) -> PaymentGateway:
    gateway = getattr(request.app.state, "payment_gateway", None)
    if gateway is None:
        raise HTTPException(status_code=503, detail="Payment provider unavailable")
    return gateway


@router.post("", status_code=201, response_model=OrderResponse)
def place_order(
    request: OrderRequest,
    customer_id: Annotated[str, Depends(current_customer)],
    db: Annotated[Session, Depends(get_session)],
    gateway: Annotated[PaymentGateway, Depends(get_gateway)],
    idempotency_key: Annotated[str, Header(min_length=1, max_length=64)],
) -> OrderResponse:
    quantities: Counter[str] = Counter()
    for item in request.items:
        quantities[item.sku] += item.quantity
    try:
        order = create_order(
            db,
            gateway,
            customer_id=customer_id,
            request_id=idempotency_key,
            quantities=quantities,
            payment_token=request.payment_token,
        )
    except InsufficientStock as error:
        raise HTTPException(status_code=409, detail=f"Unavailable SKU: {error}") from error
    except PaymentDeclined as error:
        raise HTTPException(status_code=402, detail=str(error)) from error

    return OrderResponse(id=order.id, total_cents=order.total_cents)
