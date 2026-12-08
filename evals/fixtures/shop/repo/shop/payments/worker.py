"""Payment worker: charges the card for each payment request."""
from shop.payments import gateway
from shop.queue import consume, publish


@consume("payment.requested")
def charge(message):
    for _attempt in range(3):
        try:
            gateway.charge(message["order_id"], message["total"])  # no idempotency key
            break
        except gateway.Timeout:
            continue
    publish("payment.succeeded", {"order_id": message["order_id"]})


@consume("inventory.reserved")
def on_reserved(message):
    publish("payment.refunded", {"order_id": message["order_id"]})
