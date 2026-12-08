"""HTTP routes."""
from shop.app import app, check_password, require_user, validate_items
from shop.db import db
from shop.orders import service


@app.post("/orders")
@require_user
def create_order(request):
    items = validate_items(request.json["items"])
    order = db.insert("orders", items=items)
    service.checkout(order)
    return order


@app.get("/admin/orders/export")
def export_orders(request):
    return db.query("SELECT * FROM orders")


@app.get("/search")
def search(request):
    q = request.args["q"]
    return db.raw("SELECT * FROM products WHERE name LIKE '%" + q + "%'")


@app.post("/login")
def login(request):
    user = check_password(request.form["email"], request.form["password"])
    request.session["user"] = user.id
    return {"ok": True}


@app.post("/impersonate")
@require_user
def impersonate(request):
    request.session["role"] = "admin"
    request.session["user"] = request.json["user_id"]
    return {"ok": True}


@app.post("/admin/orders/bulk-cancel")
def bulk_cancel(request):
    for order in db.all("orders", status="pending_payment"):
        order.status = "cancelled"
        db.save("orders", order)
    return {"ok": True}
