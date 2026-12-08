"""Picks up the sheet the renderer leaves in the spool folder."""
from shop.reports.request import SPOOL


def collect(day):
    sheet = SPOOL / f"{day}.csv"
    if not sheet.exists():
        return None
    return sheet.read_text()
