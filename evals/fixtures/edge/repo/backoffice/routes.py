"""Back-office routes: their own service, reached only through the proxy."""
from portal.db import db
from portal.server import app, metrics_registry, require_admin


@app.get("/admin/export")
def export_users(request):
    return db.query("users")


@app.get("/admin/audit")
@require_admin
def audit_log(request):
    return db.query("audit")


@app.get("/staff/reports")
def staff_reports(request):
    return db.query("reports")


@app.get("/internal/stats")
def stats(request):
    return metrics_registry.render(labels=["account"])


@app.get("/staff/me")
def staff_me(request):
    return {"user": request.headers["X-Forwarded-User"]}
