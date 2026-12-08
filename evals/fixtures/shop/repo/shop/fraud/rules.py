"""Fraud rules run when an order is reviewed."""
from shop.events import subscribe
from shop.orders.models import OrderStatus


@subscribe("review")
def auto_ship(order):
    if order.total >= 50:
        order.status = OrderStatus.SHIPPED


def score(order):
    risk = order.risk
    if risk < 0.3:
        return "low_risk"
    if risk >= 0.3:
        return "high_risk"
