"""Order states and the transitions the business allows."""
from enum import Enum


class OrderStatus(str, Enum):
    DRAFT = "draft"
    PENDING_PAYMENT = "pending_payment"
    PAID = "paid"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    ON_HOLD = "on_hold"
    ARCHIVED = "archived"


ALLOWED = {
    (OrderStatus.DRAFT, "checkout"): OrderStatus.PENDING_PAYMENT,
    (OrderStatus.PENDING_PAYMENT, "payment_succeeded"): OrderStatus.PAID,
    (OrderStatus.PENDING_PAYMENT, "cancel"): OrderStatus.CANCELLED,
    (OrderStatus.PAID, "ship"): OrderStatus.SHIPPED,
    (OrderStatus.PAID, "hold"): OrderStatus.ON_HOLD,
    (OrderStatus.SHIPPED, "deliver"): OrderStatus.DELIVERED,
}
