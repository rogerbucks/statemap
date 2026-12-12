"""Ledger routes: the public side."""
from ledger.server import app, require_user


@app.get("/ledger/entries")
@require_user
def list_entries(request):
    return [{"id": 1, "amount": 10}]


@app.get("/status")
def status(request):
    return "ok"
