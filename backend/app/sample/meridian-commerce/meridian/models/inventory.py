from sqlalchemy import CheckConstraint, String
from sqlalchemy.orm import Mapped, mapped_column

from meridian.db.session import Base


class InventoryItem(Base):
    __tablename__ = "inventory"
    __table_args__ = (CheckConstraint("available >= 0", name="nonnegative_inventory"),)

    sku: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    available: Mapped[int]
    unit_price_cents: Mapped[int]
