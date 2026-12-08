"""Order workflow: the code that moves orders between states."""
from shop.db import db
from shop.events import subscribe
from shop.orders.models import ALLOWED, OrderStatus
from shop.queue import consume, publish
from shop.shipping import courier


def _move(order, event):
    order.status = ALLOWED[(order.status, event)]
    db.save("orders", order)


def checkout(order):
    _move(order, "checkout")
    publish("payment.requested", {"order_id": order.id, "total": order.total})


@consume("payment.succeeded")
def on_payment_succeeded(message):
    order = db.get("orders", message["order_id"])
    _move(order, "payment_succeeded")


def cancel(order):
    _move(order, "cancel")


def hold(order):
    _move(order, "hold")


def ship(order):
    courier.book(order)  # network call; raises CourierError and nothing catches it
    _move(order, "ship")


@subscribe("review")
def on_review(order):
    if order.total > 100:
        order.status = OrderStatus.ON_HOLD


def force_ship(order):
    """Support shortcut: ships a draft order straight away."""
    if order.status == OrderStatus.DRAFT:
        order.status = OrderStatus.SHIPPED
        db.save("orders", order)
