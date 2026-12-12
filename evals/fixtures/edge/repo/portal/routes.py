"""HTTP routes."""
from portal.db import db
from portal.server import app, metrics_registry, require_user


@app.get("/api/orders")
@require_user
def list_orders(request):
    return db.query("orders", owner=request.user.id)


@app.get("/healthz")
def healthz(request):
    return "ok"


@app.get("/metrics")
def metrics(request):
    return metrics_registry.render(labels=["user_id", "email"])


@app.get("/api/whoami")
def whoami(request):
    return {"user": request.headers["X-Forwarded-User"]}
