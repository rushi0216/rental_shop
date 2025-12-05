import csv
import io
import json
import os
import sys
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path
from uuid import uuid4

from flask import (
    Flask,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from sqlalchemy.orm import joinedload
from werkzeug.utils import secure_filename

if __package__:
    from .analytics import get_dashboard_metrics
    from .database import db, init_app as init_db
    from .models import Customer, Item, OnlineOrder, Rental, RentalItem, User
else:  # pragma: no cover - support running as `python rental_app/app.py`
    sys.path.append(str(Path(__file__).resolve().parent))
    from analytics import get_dashboard_metrics  # type: ignore
    from database import db, init_app as init_db  # type: ignore
    from models import Customer, Item, OnlineOrder, Rental, RentalItem, User  # type: ignore


def create_app():
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
        "DATABASE_URL", "sqlite:///rental_shop.db"
    )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-key")
    upload_folder = os.path.join(app.static_folder, "uploads")
    os.makedirs(upload_folder, exist_ok=True)
    app.config["UPLOAD_FOLDER"] = upload_folder

    init_db(app)
    with app.app_context():
        ensure_default_users()
    register_routes(app)
    return app


ITEM_IMAGE_PATTERNS = [
    ("chair", "images/gallery/asset_03.jpg"),
    ("cocktail", "images/gallery/asset_02.jpg"),
    ("table", "images/gallery/asset_07.jpg"),
    ("tent", "images/gallery/asset_08.jpg"),
    ("light", "images/gallery/asset_05.jpg"),
    ("sofa", "images/gallery/asset_06.jpg"),
    ("fan", "images/gallery/asset_10.jpg"),
    ("cooler", "images/gallery/asset_18.jpg"),
    ("stage", "images/gallery/asset_19.jpg"),
    ("speaker", "images/gallery/asset_09.jpg"),
    ("generator", "images/gallery/asset_16.jpg"),
]

DEFAULT_ITEM_IMAGE = "images/gallery/asset_01.jpg"

DEFAULT_USERS = [
    {"username": "rushi", "password": "owner123", "role": "owner"},
    {"username": "varshith", "password": "employee123", "role": "employee"},
]


def _resolve_item_image(item: Item) -> str:
    if item.image_url:
        return item.image_url
    searchable = f"{item.name} {item.category or ''}".lower()
    for keyword, path in ITEM_IMAGE_PATTERNS:
        if keyword in searchable:
            return path
    return DEFAULT_ITEM_IMAGE


def _save_uploaded_image(file_storage):
    if not file_storage or not file_storage.filename:
        return None
    filename = secure_filename(file_storage.filename)
    if not filename:
        return None
    _, ext = os.path.splitext(filename)
    if not ext:
        ext = ".jpg"
    new_name = f"{uuid4().hex}{ext}"
    upload_folder = current_app.config["UPLOAD_FOLDER"]
    os.makedirs(upload_folder, exist_ok=True)
    save_path = os.path.join(upload_folder, new_name)
    file_storage.save(save_path)
    return f"uploads/{new_name}"


def login_required(roles=None):
    """Simple role-aware decorator for admin-only routes."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            if not session.get("user_id"):
                flash("Please log in to access this area.", "error")
                return redirect(url_for("login", next=request.path))
            if roles and session.get("role") not in roles:
                flash("You do not have access to that area.", "error")
                return redirect(url_for("dashboard"))
            return view_func(*args, **kwargs)

        return wrapped

    return decorator


def ensure_default_users():
    """Seed a couple of default accounts for owner/employee roles."""
    for user_def in DEFAULT_USERS:
        existing = User.query.filter_by(username=user_def["username"]).first()
        if existing:
            continue
        new_user = User(username=user_def["username"], role=user_def["role"])
        new_user.set_password(user_def["password"])
        db.session.add(new_user)
    db.session.commit()


def register_routes(app: Flask):
    @app.before_request
    def load_current_user():
        user_id = session.get("user_id")
        g.user = User.query.get(user_id) if user_id else None

    @app.route("/")
    def home():
        items = Item.query.filter_by(is_active=True).order_by(Item.name.asc()).all()
        item_cards = [{"model": item, "image": _resolve_item_image(item)} for item in items]
        return render_template("home.html", item_cards=item_cards)

    @app.route("/dashboard")
    @login_required(roles={"owner"})
    def dashboard():
        start_str = request.args.get("from")
        end_str = request.args.get("to")
        try:
            end_date = datetime.strptime(end_str, "%Y-%m-%d").date() if end_str else date.today()
        except ValueError:
            end_date = date.today()
        try:
            start_date = datetime.strptime(start_str, "%Y-%m-%d").date() if start_str else end_date - timedelta(days=6)
        except ValueError:
            start_date = end_date - timedelta(days=6)
        if start_date > end_date:
            start_date = end_date
        metrics = get_dashboard_metrics(start_date=start_date, end_date=end_date)
        rentals = Rental.query.order_by(Rental.created_at.desc()).limit(5).all()
        orders = OnlineOrder.query.order_by(OnlineOrder.created_at.desc()).limit(5).all()
        return render_template(
            "dashboard.html",
            metrics=metrics,
            recent_rentals=rentals,
            recent_orders=orders,
            start_date=start_date,
            end_date=end_date,
        )

    @app.get("/dashboard/export")
    @login_required(roles={"owner"})
    def dashboard_export():
        start_str = request.args.get("from")
        end_str = request.args.get("to")
        try:
            end_date = datetime.strptime(end_str, "%Y-%m-%d").date() if end_str else date.today()
        except ValueError:
            end_date = date.today()
        try:
            start_date = datetime.strptime(start_str, "%Y-%m-%d").date() if start_str else end_date - timedelta(days=6)
        except ValueError:
            start_date = end_date - timedelta(days=6)
        if start_date > end_date:
            start_date = end_date
        metrics = get_dashboard_metrics(start_date=start_date, end_date=end_date)

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Section", "Label", "Value"])
        writer.writerow(["Summary", "Revenue Today", metrics["revenue_today"]])
        writer.writerow(["Summary", f"Revenue ({metrics['start_date']} → {metrics['end_date']})", metrics["revenue_range"]])
        writer.writerow(["Summary", f"Profit ({metrics['start_date']} → {metrics['end_date']})", metrics["profit_range"]])
        writer.writerow(["Summary", "Active Rentals", metrics["active_contracts"]])

        writer.writerow([])
        writer.writerow(["Sales Trend", "Date", "Total"])
        for row in metrics["sales_trend"]:
            writer.writerow(["Trend", row["date"], row["total"]])

        writer.writerow([])
        writer.writerow(["Top Items", "Item", "Quantity"])
        for item in metrics["top_items"]:
            writer.writerow(["Top Item", item["name"], item["quantity"]])

        writer.writerow([])
        writer.writerow(["Busiest Dates", "Date", "Bookings"])
        for day in metrics["busiest_dates"]:
            writer.writerow(["Busiest", day["date"], day["count"]])

        response = current_app.response_class(
            output.getvalue(),
            mimetype="text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="dashboard_{metrics["start_date"]}_to_{metrics["end_date"]}.csv"'
            },
        )
        return response

    @app.route("/login", methods=["GET", "POST"])
    def login():
        role_hint = request.args.get("role")
        default_next = url_for("dashboard") if role_hint == "owner" else url_for("rentals_list")
        next_url = request.args.get("next") or default_next
        if request.method == "POST":
            next_url = request.form.get("next") or next_url
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            user = User.query.filter_by(username=username).first()
            if not user or not user.check_password(password):
                flash("Invalid credentials. Try again.", "error")
                return redirect(url_for("login", role=role_hint, next=next_url))
            if role_hint and user.role != role_hint:
                flash("Please use the correct login for your role.", "error")
                return redirect(url_for("login", role=role_hint, next=next_url))
            session["user_id"] = user.id
            session["role"] = user.role
            session["username"] = user.username
            flash(f"Signed in as {user.role.title()}.", "success")
            return redirect(next_url)
        return render_template("login.html", role_hint=role_hint, next_url=next_url)

    @app.get("/logout")
    def logout():
        session.clear()
        flash("Signed out.", "success")
        return redirect(url_for("home"))

    @app.route("/items", methods=["GET", "POST"])
    @login_required(roles={"owner"})
    def manage_items():
        if request.method == "POST":
            try:
                rental_price = float(request.form["rental_price_per_day"])
                quantity_total = int(request.form["quantity_total"])
                maintenance_cost = float(request.form.get("maintenance_cost_per_day", 0))
            except (ValueError, KeyError):
                flash("Please provide valid numeric values for price and quantity.", "error")
                return redirect(url_for("manage_items"))

            image_url = request.form.get("image_url", "").strip() or None
            upload_path = _save_uploaded_image(request.files.get("image_file"))
            image_reference = upload_path or image_url

            item = Item(
                name=request.form["name"].strip(),
                category=request.form.get("category", "").strip(),
                description=request.form.get("description", "").strip(),
                rental_price_per_day=rental_price,
                maintenance_cost_per_day=maintenance_cost,
                image_url=image_reference,
                quantity_total=quantity_total,
                quantity_available=quantity_total,
            )
            db.session.add(item)
            db.session.commit()
            flash("Item added successfully.", "success")
            return redirect(url_for("manage_items"))

        items = Item.query.order_by(Item.name.asc()).all()

        item_cards = [{"model": item, "image": _resolve_item_image(item)} for item in items]

        return render_template(
            "items.html",
            items=items,
            item_cards=item_cards,
        )

    @app.post("/items/<int:item_id>/update")
    @login_required(roles={"owner"})
    def update_item(item_id: int):
        item = Item.query.get_or_404(item_id)
        try:
            rental_price = float(request.form.get("rental_price_per_day", item.rental_price_per_day))
            maintenance_cost = float(
                request.form.get("maintenance_cost_per_day", item.maintenance_cost_per_day)
            )
            quantity_total = int(request.form.get("quantity_total", item.quantity_total))
            quantity_available = int(
                request.form.get("quantity_available", item.quantity_available)
            )
        except ValueError:
            flash("Invalid numeric values for item update.", "error")
            return redirect(url_for("manage_items"))

        quantity_available = min(quantity_available, quantity_total)
        item.rental_price_per_day = rental_price
        item.maintenance_cost_per_day = maintenance_cost
        item.quantity_total = quantity_total
        item.quantity_available = quantity_available

        new_upload = _save_uploaded_image(request.files.get("image_file"))
        if new_upload:
            item.image_url = new_upload
        else:
            url_value = request.form.get("image_url", "").strip()
            if url_value:
                item.image_url = url_value
        db.session.commit()
        flash("Item updated.", "success")
        return redirect(url_for("manage_items"))

    @app.route("/rentals")
    @login_required(roles={"owner", "employee"})
    def rentals_list():
        status_filter = request.args.get("status", "").strip().lower()
        search = request.args.get("q", "").strip()
        start_str = request.args.get("from")
        end_str = request.args.get("to")

        try:
            start_date = datetime.strptime(start_str, "%Y-%m-%d").date() if start_str else None
        except ValueError:
            start_date = None
        try:
            end_date = datetime.strptime(end_str, "%Y-%m-%d").date() if end_str else None
        except ValueError:
            end_date = None

        if not start_date and not end_date:
            start_date = date.today() - timedelta(days=29)

        rentals = (
            Rental.query.options(
                joinedload(Rental.customer),
                joinedload(Rental.items).joinedload(RentalItem.item),
            )
        )
        if status_filter in Rental.STATUS_CHOICES:
            rentals = rentals.filter(Rental.status == status_filter)
        if search:
            like_term = f"%{search}%"
            rentals = rentals.filter(
                (Rental.customer.has(Customer.full_name.ilike(like_term)))
                | (Rental.customer.has(Customer.phone.ilike(like_term)))
            )
        if start_date:
            rentals = rentals.filter(Rental.created_at >= datetime.combine(start_date, datetime.min.time()))
        if end_date:
            rentals = rentals.filter(Rental.created_at <= datetime.combine(end_date, datetime.max.time()))

        rentals = rentals.order_by(Rental.created_at.desc(), Rental.start_date.desc()).all()
        items = Item.query.order_by(Item.name).all()
        active_count = (
            Rental.query.filter(Rental.status.in_(("booked", "out"))).count()
        )
        return render_template(
            "rentals.html",
            rentals=rentals,
            items=items,
            active_count=active_count,
            status_filter=status_filter,
            search=search,
            from_date=start_date,
            to_date=end_date,
        )

    @app.get("/rentals/export")
    @login_required(roles={"owner"})
    def export_rentals():
        status_filter = request.args.get("status", "").strip().lower()
        search = request.args.get("q", "").strip()
        start_str = request.args.get("from")
        end_str = request.args.get("to")

        try:
            start_date = datetime.strptime(start_str, "%Y-%m-%d").date() if start_str else None
        except ValueError:
            start_date = None
        try:
            end_date = datetime.strptime(end_str, "%Y-%m-%d").date() if end_str else None
        except ValueError:
            end_date = None
        if not start_date and not end_date:
            start_date = date.today() - timedelta(days=29)

        rentals = (
            Rental.query.options(joinedload(Rental.customer))
        )
        if status_filter in Rental.STATUS_CHOICES:
            rentals = rentals.filter(Rental.status == status_filter)
        if search:
            like_term = f"%{search}%"
            rentals = rentals.filter(
                (Rental.customer.has(Customer.full_name.ilike(like_term)))
                | (Rental.customer.has(Customer.phone.ilike(like_term)))
            )
        if start_date:
            rentals = rentals.filter(Rental.created_at >= datetime.combine(start_date, datetime.min.time()))
        if end_date:
            rentals = rentals.filter(Rental.created_at <= datetime.combine(end_date, datetime.max.time()))

        rentals = rentals.order_by(Rental.created_at.desc()).all()

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Rental ID", "Customer", "Phone", "Start", "End", "Booked", "Status", "Channel", "Total"])
        for rental in rentals:
            writer.writerow([
                rental.id,
                rental.customer.full_name,
                rental.customer.phone,
                rental.start_date,
                rental.end_date,
                rental.created_at.date(),
                rental.status,
                rental.channel,
                rental.total_amount,
            ])

        response = current_app.response_class(
            output.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=rentals.csv"},
        )
        return response

    @app.route("/rentals/new", methods=["GET", "POST"])
    @login_required(roles={"owner", "employee"})
    def new_rental():
        items = Item.query.filter_by(is_active=True).order_by(Item.name).all()
        if not items:
            flash("Add items to the catalog before creating rentals.", "error")
            return redirect(url_for("manage_items"))

        if request.method == "POST":
            form = request.form
            phone_digits = "".join(ch for ch in form.get("phone", "") if ch.isdigit())
            if len(phone_digits) != 10:
                flash("Phone number must be 10 digits.", "error")
                return redirect(url_for("new_rental"))
            try:
                start_date = datetime.strptime(form["start_date"], "%Y-%m-%d").date()
                end_date = datetime.strptime(form["end_date"], "%Y-%m-%d").date()
            except (ValueError, KeyError):
                flash("Invalid dates supplied.", "error")
                return redirect(url_for("new_rental"))

            if end_date < start_date:
                flash("End date cannot be before start date.", "error")
                return redirect(url_for("new_rental"))

            customer = Customer.query.filter_by(phone=form["phone"].strip()).first()
            if not customer:
                customer = Customer(
                    full_name=form["customer_name"].strip(),
                    phone=form["phone"].strip(),
                    email=form.get("email", "").strip(),
                    address=form.get("address", "").strip(),
                )
                db.session.add(customer)
                db.session.flush()
            else:
                customer.full_name = form["customer_name"].strip()
                customer.email = form.get("email", customer.email)
                customer.address = form.get("address", customer.address)

            rental = Rental(
                customer=customer,
                start_date=start_date,
                end_date=end_date,
                status=form.get("status", "booked"),
                deposit_amount=float(form.get("deposit_amount", 0) or 0),
                channel=form.get("channel", "walk-in"),
                notes=form.get("notes", "").strip(),
            )
            db.session.add(rental)

            item_ids = request.form.getlist("item_id")
            quantities = request.form.getlist("quantity")

            if not item_ids:
                flash("Select at least one item for the rental.", "error")
                return redirect(url_for("new_rental"))

            for item_id, qty in zip(item_ids, quantities):
                if not item_id or not qty:
                    continue
                item = Item.query.get(int(item_id))
                quantity = int(qty)
                if quantity <= 0:
                    continue
                if not item:
                    continue
                if item.quantity_available < quantity:
                    flash(f"Not enough {item.name} available.", "error")
                    db.session.rollback()
                    return redirect(url_for("new_rental"))

                item.mark_reserved(quantity)
                rental_item = RentalItem(
                    rental=rental,
                    item=item,
                    quantity=quantity,
                    unit_price_per_day=item.rental_price_per_day,
                    maintenance_cost_per_day=item.maintenance_cost_per_day,
                    days=(rental.end_date - rental.start_date).days + 1,
                )
                db.session.add(rental_item)

            rental.recompute_totals()
            db.session.commit()
            flash("Rental recorded successfully.", "success")
            return redirect(url_for("rentals_list"))

        customers = Customer.query.order_by(Customer.full_name).all()
        return render_template(
            "rental_form.html", items=items, customers=customers, today=date.today()
        )

    @app.post("/rentals/<int:rental_id>/status")
    @login_required(roles={"owner", "employee"})
    def update_rental_status(rental_id: int):
        rental = Rental.query.get_or_404(rental_id)
        status = request.form.get("status", rental.status)
        if status not in Rental.STATUS_CHOICES:
            flash("Invalid rental status.", "error")
            return redirect(url_for("rentals_list"))

        previous_status = rental.status
        rental.status = status

        if status in {"returned", "cancelled"} and not rental.inventory_reconciled:
            for rental_item in rental.items:
                rental_item.item.mark_returned(rental_item.quantity)
            rental.inventory_reconciled = True

        if previous_status in {"cancelled", "returned"} and status in {"booked", "out"}:
            # Re-reserve if moving back to active
            for rental_item in rental.items:
                if rental_item.item.quantity_available < rental_item.quantity:
                    flash(f"Not enough {rental_item.item.name} available to reopen this rental.", "error")
                    rental.status = previous_status
                    db.session.rollback()
                    return redirect(url_for("rentals_list"))
                rental_item.item.mark_reserved(rental_item.quantity)
            rental.inventory_reconciled = False

        db.session.commit()
        flash("Rental status updated.", "success")
        return redirect(url_for("rentals_list"))

    @app.route("/online-order", methods=["GET", "POST"])
    def online_order():
        items = Item.query.filter_by(is_active=True).order_by(Item.name).all()
        display_items = [
            {
                "id": item.id,
                "name": item.name,
                "available": item.quantity_available,
                "price": item.rental_price_per_day,
                "image": _resolve_item_image(item),
            }
            for item in items
        ]
        if request.method == "POST":
            form = request.form
            phone_digits = "".join(ch for ch in form.get("phone", "") if ch.isdigit())
            if len(phone_digits) != 10:
                flash("Phone number must be 10 digits.", "error")
                return redirect(url_for("online_order"))
            try:
                event_date = datetime.strptime(form["event_date"], "%Y-%m-%d").date()
                rental_start = datetime.strptime(form["rental_start_date"], "%Y-%m-%d").date()
                rental_end = datetime.strptime(form["rental_end_date"], "%Y-%m-%d").date()
            except (ValueError, KeyError):
                flash("Enter valid event and rental dates.", "error")
                return redirect(url_for("online_order"))

            if rental_end < rental_start:
                flash("Rental end date cannot be before start date.", "error")
                return redirect(url_for("online_order"))

            requested_items_payload = []
            for item_id, qty in zip(form.getlist("item_id"), form.getlist("quantity")):
                if not item_id or not qty:
                    continue
                item = Item.query.get(int(item_id))
                if not item:
                    continue
                requested_items_payload.append(
                    {
                        "item_id": item.id,
                        "name": item.name,
                        "quantity": int(qty),
                        "unit_price_per_day": item.rental_price_per_day,
                    }
                )

            if not requested_items_payload:
                flash("Add at least one item to the request.", "error")
                return redirect(url_for("online_order"))

            order = OnlineOrder(
                customer_name=form["customer_name"].strip(),
                phone=form["phone"].strip(),
                email=form.get("email", "").strip(),
                event_date=event_date,
                rental_start_date=rental_start,
                rental_end_date=rental_end,
                requested_items=json.dumps(requested_items_payload),
                notes=form.get("notes", "").strip(),
            )
            db.session.add(order)
            db.session.commit()
            flash("Request submitted! We will confirm shortly.", "success")
            return redirect(url_for("online_order"))

        return render_template("online_order.html", display_items=display_items)

    @app.route("/orders")
    @login_required(roles={"owner", "employee"})
    def orders_list():
        status_filter = request.args.get("status", "").strip().lower()
        search = request.args.get("q", "").strip()
        start_str = request.args.get("from")
        end_str = request.args.get("to")

        query = OnlineOrder.query
        if status_filter in OnlineOrder.STATUS_CHOICES:
            query = query.filter(OnlineOrder.status == status_filter)
        if search:
            like_term = f"%{search}%"
            query = query.filter(
                (OnlineOrder.customer_name.ilike(like_term))
                | (OnlineOrder.phone.ilike(like_term))
            )

        try:
            start_date = datetime.strptime(start_str, "%Y-%m-%d").date() if start_str else None
        except ValueError:
            start_date = None
        try:
            end_date = datetime.strptime(end_str, "%Y-%m-%d").date() if end_str else None
        except ValueError:
            end_date = None

        if not start_date and not end_date:
            start_date = date.today() - timedelta(days=29)
        if start_date:
            query = query.filter(OnlineOrder.created_at >= datetime.combine(start_date, datetime.min.time()))
        if end_date:
            query = query.filter(OnlineOrder.created_at <= datetime.combine(end_date, datetime.max.time()))

        orders = query.order_by(OnlineOrder.created_at.desc()).all()
        return render_template(
            "orders.html",
            orders=orders,
            status_filter=status_filter,
            search=search,
            from_date=start_date,
            to_date=end_date,
        )

    @app.post("/orders/<int:order_id>/status")
    @login_required(roles={"owner", "employee"})
    def update_order_status(order_id: int):
        order = OnlineOrder.query.get_or_404(order_id)
        status = request.form.get("status", order.status)
        if status not in OnlineOrder.STATUS_CHOICES:
            flash("Invalid order status.", "error")
            return redirect(url_for("orders_list"))
        order.status = status
        db.session.commit()
        flash("Order updated.", "success")
        return redirect(url_for("orders_list"))

    @app.route("/rentals/<int:rental_id>/bill")
    @login_required(roles={"owner", "employee"})
    def rental_bill(rental_id: int):
        rental = (
            Rental.query.options(
                joinedload(Rental.customer),
                joinedload(Rental.items).joinedload(RentalItem.item),
            )
            .filter(Rental.id == rental_id)
            .first_or_404()
        )
        line_items = []
        for rental_item in rental.items:
            days = rental_item.days or rental.rental_days()
            total = round(rental_item.unit_price_per_day * rental_item.quantity * days, 2)
            line_items.append(
                {
                    "name": rental_item.item.name,
                    "qty": rental_item.quantity,
                    "days": days,
                    "rate": rental_item.unit_price_per_day,
                    "total": total,
                }
            )

        due_amount = 0 if rental.status in {"returned", "cancelled"} else max(0, rental.total_amount - rental.deposit_amount)

        invoice = {
            "title": "Rental Invoice",
            "subtitle": f"Rental #{rental.id}",
            "status": rental.status.title(),
            "customer": {
                "name": rental.customer.full_name,
                "phone": rental.customer.phone,
                "email": rental.customer.email,
                "address": rental.customer.address,
            },
            "dates": {
                "start": rental.start_date,
                "end": rental.end_date,
                "created": rental.created_at.date(),
            },
            "lines": line_items,
            "summary": {
                "subtotal": rental.total_amount,
                "deposit": rental.deposit_amount,
                "due": due_amount,
                "profit": None,
            },
            "notes": rental.notes,
        }

        return render_template("invoice.html", invoice=invoice)

    @app.route("/orders/<int:order_id>/bill")
    @login_required(roles={"owner", "employee"})
    def order_bill(order_id: int):
        order = OnlineOrder.query.get_or_404(order_id)
        requested_items = order.requested_items_list()
        if order.rental_start_date and order.rental_end_date:
            days = (order.rental_end_date - order.rental_start_date).days + 1
            days = max(days, 1)
        else:
            days = 1

        line_items = []
        subtotal = 0.0
        for item in requested_items:
            rate = item.get("unit_price_per_day") or item.get("price") or 0
            qty = int(item.get("quantity", 1))
            total = round(rate * qty * days, 2)
            subtotal += total
            line_items.append(
                {
                    "name": item.get("name", "Item"),
                    "qty": qty,
                    "days": days,
                    "rate": rate,
                    "total": total,
                }
            )

        invoice = {
            "title": "Order Estimate",
            "subtitle": f"Online Order #{order.id}",
            "status": order.status.title(),
            "customer": {
                "name": order.customer_name,
                "phone": order.phone,
                "email": order.email,
            },
            "dates": {
                "event": order.event_date,
                "start": order.rental_start_date,
                "end": order.rental_end_date,
                "created": order.created_at.date(),
            },
            "lines": line_items,
            "summary": {
                "subtotal": round(subtotal, 2),
                "deposit": 0,
                "due": round(subtotal, 2),
                "profit": None,
            },
            "notes": order.notes,
            "is_estimate": True,
        }

        return render_template("invoice.html", invoice=invoice)

app = create_app()


if __name__ == "__main__":
    app.run(debug=True)
