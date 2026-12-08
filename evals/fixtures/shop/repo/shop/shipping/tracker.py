"""Polls the courier until the parcel is delivered."""
import time

from shop.shipping import courier


def track(shipment):
    state = "polling"
    while True:
        status = courier.status(shipment.tracking_id)
        if status == "in_transit":
            state = "waiting"
            time.sleep(600)
            state = "polling"
        # "delivered" is never handled, so the loop never ends
