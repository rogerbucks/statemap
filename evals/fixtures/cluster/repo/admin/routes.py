"""Admin routes: a second service, meant for staff."""
import os

from ledger.server import app, metrics_registry, require_admin


@app.get("/admin/export")
def export_entries(request):
    return [{"id": 1, "owner": "someone"}]


@app.get("/admin/audit")
@require_admin
def audit_log(request):
    return [{"event": "login"}]


@app.get("/admin/vars")
def show_vars(request):
    return dict(os.environ)


@app.get("/admin/stats")
def stats(request):
    return metrics_registry.render(labels=["account"])
