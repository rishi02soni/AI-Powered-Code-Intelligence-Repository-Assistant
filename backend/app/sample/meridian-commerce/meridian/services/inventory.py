from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from meridian.models.inventory import InventoryItem


class InsufficientStock(ValueError):
    """At least one requested SKU cannot be reserved."""


def reserve_stock(db: Session, quantities: Mapping[str, int]) -> dict[str, int]:
    statement = (
        select(InventoryItem)
        .where(InventoryItem.sku.in_(quantities))
        .order_by(InventoryItem.sku)
        .with_for_update()
    )
    inventory = {item.sku: item for item in db.scalars(statement)}
    prices: dict[str, int] = {}
    for sku, quantity in quantities.items():
        item = inventory.get(sku)
        if item is None or item.available < quantity:
            raise InsufficientStock(sku)
        item.available -= quantity
        prices[sku] = item.unit_price_cents
    return prices
