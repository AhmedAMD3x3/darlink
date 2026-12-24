"""HTTP layer. Each blueprint reads the request, calls a service and renders a page."""
from datetime import date, timedelta
from functools import wraps

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request,
                   send_from_directory, session, url_for)

from .models import PROPERTY_TYPES, REPORT_REASONS, VISIT_HOURS
from .services import (AdminService, AppointmentService, AuthService, FavoriteService, ListingService,
                       NotificationService, ReportService, RuleError, TransactionService)

auth = Blueprint("auth", __name__)
catalog = Blueprint("catalog", __name__)
customer = Blueprint("customer", __name__)
publisher = Blueprint("publisher", __name__, url_prefix="/publisher")
admin = Blueprint("admin", __name__, url_prefix="/admin")


def requires(kind=None):
    """Allow only logged-in users, optionally of one kind: customer, publisher or admin."""
    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                flash("Log in to continue.", "info")
                return redirect(url_for("auth.login", next=request.full_path if request.method == "GET" else None))
            if kind and not getattr(g.user, f"is_{kind}"):
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorate


def run(action, success):
    """Run a one-click action and show its result as a message."""
    try:
        action()
        flash(success, "success")
    except RuleError as error:
        flash(error.message, "error")


# ================================================================ accounts
@auth.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for(g.user.home_endpoint))
    errors = {}
    if request.method == "POST":
        try:
            user = AuthService.register(request.form)
            start_session(user)
            flash(f"Welcome to DarLink, {user.full_name.split()[0]}.", "success")
            return redirect(url_for(user.home_endpoint))
        except RuleError as error:
            errors = error.fields
    return render_template("register.html", errors=errors), 422 if errors else 200


def start_session(user):
    session.clear()  # a new session on every login prevents session fixation
    session["user_id"] = user.user_id
    session.permanent = True


@auth.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for(g.user.home_endpoint))
    message = None
    if request.method == "POST":
        try:
            user = AuthService.login(request.form.get("email"), request.form.get("password"))
            start_session(user)
            target = request.args.get("next", "")
            local = target.startswith("/") and not target.startswith("//") and "\\" not in target
            return redirect(target if local else url_for(user.home_endpoint))
        except RuleError as error:
            message = error.message
    return render_template("login.html", message=message), 401 if message else 200


@auth.post("/logout")
def logout():
    session.clear()
    flash("You are logged out.", "info")
    return redirect(url_for("catalog.home"))


@auth.route("/profile", methods=["GET", "POST"])
@requires()
def profile():
    errors = {}
    if request.method == "POST":
        try:
            if request.form.get("form") == "password":
                AuthService.change_password(g.user, request.form)
                flash("Password changed.", "success")
            else:
                AuthService.update_profile(g.user, request.form)
                flash("Profile saved.", "success")
            return redirect(url_for("auth.profile"))
        except RuleError as error:
            errors = error.fields
    return render_template("profile.html", errors=errors), 422 if errors else 200


@auth.get("/notifications")
@requires()
def notifications():
    items = NotificationService.list_for(g.user)
    NotificationService.mark_all_read(g.user)
    return render_template("notifications.html", items=items)


# ================================================================ public catalogue
@catalog.get("/")
def home():
    return render_template("home.html", latest=ListingService.search(request.args)["items"][:6] if not request.args else [],
                           cities=ListingService.cities())


@catalog.get("/search")
def search():
    page = request.args.get("page", 1, type=int) or 1
    error, errors = None, {}
    try:
        result = ListingService.search(request.args, page)
    except RuleError as problem:
        error, errors = problem.message, problem.fields
        result = {"items": [], "total": 0, "page": 1, "pages": 1}
    query = {k: v for k, v in request.args.to_dict(flat=False).items() if k != "page"}
    return render_template("search.html", result=result, error=error, errors=errors, query=query,
                           cities=ListingService.cities(), facilities=ListingService.facilities())


@catalog.get("/property/<int:property_id>")
def details(property_id):
    prop = ListingService.get_visible(property_id, g.user)
    return render_template("property.html", p=prop)


@catalog.get("/media/<name>")
def media(name):
    return send_from_directory(current_app.config["UPLOADS"], name, max_age=86400)


@catalog.route("/property/<int:property_id>/report", methods=["GET", "POST"])
@requires()
def report(property_id):
    prop = ListingService.get_visible(property_id, g.user)
    errors = {}
    if request.method == "POST":
        try:
            ReportService.submit(g.user, property_id, request.form)
            flash("Report sent. An administrator will review it.", "success")
            return redirect(url_for("catalog.details", property_id=property_id))
        except RuleError as error:
            errors = error.fields
            if not errors:
                flash(error.message, "error")
                return redirect(url_for("catalog.details", property_id=property_id))
    return render_template("report.html", p=prop, reasons=REPORT_REASONS, errors=errors), 422 if errors else 200


@catalog.get("/receipt/<int:transaction_id>")
@requires()
def receipt(transaction_id):
    return render_template("receipt.html", t=TransactionService.get_receipt(g.user, transaction_id))


# ================================================================ customer
@customer.get("/favorites")
@requires("customer")
def favorites():
    return render_template("favorites.html", items=FavoriteService.list_for(g.user))


@customer.post("/property/<int:property_id>/favorite")
@requires("customer")
def favorite(property_id):
    saved = FavoriteService.toggle(g.user, property_id)
    flash("Saved to your favorites." if saved else "Removed from your favorites.", "success")
    back = request.form.get("back", "")
    local = back.startswith("/") and not back.startswith("//") and "\\" not in back
    return redirect(back if local else url_for("catalog.details", property_id=property_id))


@customer.route("/property/<int:property_id>/visit", methods=["GET", "POST"])
@requires("customer")
def book(property_id):
    prop = ListingService.get_visible(property_id, g.user)
    errors = {}
    if request.method == "POST":
        try:
            AppointmentService.request(g.user, property_id, request.form)
            flash("Visit requested. You will be notified when it is answered.", "success")
            return redirect(url_for("customer.visits"))
        except RuleError as error:
            errors = error.fields
            if not errors:
                flash(error.message, "error")
                return redirect(url_for("catalog.details", property_id=property_id))
    return render_template("book.html", p=prop, errors=errors, hours=VISIT_HOURS, first=date.today().isoformat(),
                           last=(date.today() + timedelta(days=60)).isoformat()), 422 if errors else 200


@customer.get("/visits")
@requires("customer")
def visits():
    return render_template("visits.html", items=AppointmentService.list_for_customer(g.user))


@customer.post("/visits/<int:appointment_id>/cancel")
@requires("customer")
def cancel_visit(appointment_id):
    run(lambda: AppointmentService.cancel(g.user, appointment_id), "Visit cancelled.")
    return redirect(url_for("customer.visits"))


# ================================================================ publisher (owner or agent)
@publisher.get("")
@requires("publisher")
def dashboard():
    items = ListingService.list_for_publisher(g.user)
    waiting = [v for v in AppointmentService.list_for_publisher(g.user) if v.status == "pending"]
    return render_template("publisher/dashboard.html", items=items, waiting=waiting,
                           receipts=TransactionService.latest_for_publisher(g.user))


def listing_form(prop, errors):
    return render_template("publisher/listing_form.html", p=prop, errors=errors, types=PROPERTY_TYPES,
                           facilities=ListingService.facilities(), cities=ListingService.cities()), 422 if errors else 200


@publisher.route("/listings/new", methods=["GET", "POST"])
@requires("publisher")
def new_listing():
    errors = {}
    if request.method == "POST":
        try:
            ListingService.publish(g.user, request.form, request.files.getlist("images"))
            flash("Listing submitted. It will be public after an administrator approves it.", "success")
            return redirect(url_for("publisher.dashboard"))
        except RuleError as error:
            errors = error.fields
    return listing_form(None, errors)


@publisher.route("/listings/<int:property_id>/edit", methods=["GET", "POST"])
@requires("publisher")
def edit_listing(property_id):
    prop = ListingService.get_owned(property_id, g.user)
    errors = {}
    if request.method == "POST":
        try:
            ListingService.update(g.user, property_id, request.form, request.files.getlist("images"))
            flash("Changes saved. The listing is back in review.", "success")
            return redirect(url_for("publisher.dashboard"))
        except RuleError as error:
            errors = error.fields
            if not errors:
                flash(error.message, "error")
                return redirect(url_for("publisher.dashboard"))
    return listing_form(prop, errors)


@publisher.post("/listings/<int:property_id>/remove")
@requires("publisher")
def remove_listing(property_id):
    run(lambda: ListingService.remove(g.user, property_id), "Listing removed.")
    return redirect(url_for("publisher.dashboard"))


@publisher.post("/listings/<int:property_id>/availability")
@requires("publisher")
def availability(property_id):
    run(lambda: ListingService.change_availability(g.user, property_id, request.form.get("availability")), "Availability updated.")
    return redirect(url_for("publisher.dashboard"))


@publisher.route("/listings/<int:property_id>/deal", methods=["GET", "POST"])
@requires("publisher")
def deal(property_id):
    prop = ListingService.get_owned(property_id, g.user)
    errors = {}
    if request.method == "POST":
        try:
            TransactionService.record(g.user, property_id, request.form)
            flash("Deal recorded and availability updated.", "success")
            return redirect(url_for("publisher.dashboard"))
        except RuleError as error:
            errors = error.fields
            if not errors:
                flash(error.message, "error")
                return redirect(url_for("publisher.dashboard"))
    return render_template("publisher/deal.html", p=prop, errors=errors,
                           customers=TransactionService.eligible_customers(property_id)), 422 if errors else 200


@publisher.get("/requests")
@requires("publisher")
def requests():
    return render_template("publisher/requests.html", items=AppointmentService.list_for_publisher(g.user))


@publisher.post("/requests/<int:appointment_id>")
@requires("publisher")
def respond(appointment_id):
    decision = request.form.get("decision")
    run(lambda: AppointmentService.respond(g.user, appointment_id, decision, request.form.get("note")), f"Visit {decision}.")
    return redirect(url_for("publisher.requests"))


# ================================================================ administrator
@admin.get("")
@requires("admin")
def dashboard():
    return render_template("admin/dashboard.html", stats=AdminService.dashboard(), activity=AdminService.activity()[:8])


@admin.get("/users")
@requires("admin")
def users():
    q, role = request.args.get("q", ""), request.args.get("role", "")
    return render_template("admin/users.html", items=AdminService.list_users(q, role), q=q, role=role)


@admin.post("/users/<int:user_id>/status")
@requires("admin")
def user_status(user_id):
    status = request.form.get("status")
    run(lambda: AdminService.set_user_status(g.user, user_id, status),
        "Account suspended." if status == "suspended" else "Account reactivated.")
    return redirect(url_for("admin.users"))


@admin.get("/listings")
@requires("admin")
def listings():
    status = request.args.get("status", "pending")
    return render_template("admin/listings.html", items=AdminService.list_listings(status), status=status)


@admin.post("/listings/<int:property_id>")
@requires("admin")
def moderate(property_id):
    decision = request.form.get("decision")
    run(lambda: AdminService.moderate(g.user, property_id, decision, request.form.get("note")), f"Listing {decision}.")
    return redirect(url_for("admin.listings"))


@admin.get("/reports")
@requires("admin")
def reports():
    status = request.args.get("status", "open")
    return render_template("admin/reports.html", items=ReportService.list_all(status), status=status, reasons=REPORT_REASONS)


@admin.post("/reports/<int:report_id>")
@requires("admin")
def resolve_report(report_id):
    decision = request.form.get("decision")
    run(lambda: ReportService.resolve(g.user, report_id, decision),
        "Listing removed and report resolved." if decision == "remove" else "Report dismissed.")
    return redirect(url_for("admin.reports"))


@admin.get("/visits")
@requires("admin")
def visits():
    status = request.args.get("status", "open")
    return render_template("admin/visits.html", items=AppointmentService.list_all(status), status=status)


@admin.post("/visits/<int:appointment_id>/cancel")
@requires("admin")
def cancel_visit(appointment_id):
    run(lambda: AppointmentService.cancel_by_admin(g.user, appointment_id, request.form.get("reason")), "Visit cancelled.")
    return redirect(url_for("admin.visits"))


@admin.get("/transactions")
@requires("admin")
def transactions():
    return render_template("admin/transactions.html", items=TransactionService.list_all(), stats=AdminService.dashboard())


@admin.get("/activity")
@requires("admin")
def activity():
    action = request.args.get("action", "")
    return render_template("admin/activity.html", items=AdminService.activity(action), action=action, types=AdminService.activity_types())
