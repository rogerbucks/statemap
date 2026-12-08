"""Leaves a request for the sheet renderer, a separate tool that is not in this repo."""
from pathlib import Path

SPOOL = Path("spool")


def write_request(day):
    SPOOL.mkdir(exist_ok=True)
    (SPOOL / f"{day}.request").write_text(day)
