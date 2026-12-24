"""DarLink application factory."""
import secrets
from datetime import timedelta
from pathlib import Path

from flask import Flask, abort, g, render_template, request, session

from . import database
from .controllers import admin, auth, catalog, customer, publisher
from .models import PROPERTY_TYPES, PURPOSES
from .services import AuthService, FavoriteService, Forbidden, NotFound, NotificationService, RateLimiter


def _secret_key(folder):
    """A random key created on first run and kept outside the source code."""
    path = folder / "secret.key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text().strip()


def create_app(instance=None, testing=False):
    root = Path(__file__).resolve().parent.parent
    folder = Path(instance) if instance else root / "instance"
    folder.mkdir(parents=True, exist_ok=True)
    app = Flask(__name__, instance_path=str(folder.resolve()))
    uploads = folder.resolve() / "uploads"
    uploads.mkdir(exist_ok=True)
    app.config.update(
        SECRET_KEY=_secret_key(folder), TESTING=testing,
        DATABASE=str(folder.resolve() / "darlink.db"), UPLOADS=str(uploads),
        RATE_LIMIT=120,  # page requests per minute from one IP address
        MAX_CONTENT_LENGTH=45 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),  # idle timeout, renewed on each request
    )
    if not Path(app.config["DATABASE"]).exists():
        database.create_schema(app.config["DATABASE"])
    app.teardown_appcontext(database.close_db)
    for blueprint in (auth, catalog, customer, publisher, admin):
        app.register_blueprint(blueprint)

    limiter = RateLimiter(app.config["RATE_LIMIT"])

    @app.before_request
    def limit_requests():
        g.user = None
        if request.endpoint not in ("static", "catalog.media") and not limiter.allow(request.remote_addr):
            abort(429)

    @app.before_request
    def load_user():
        g.user = None
        if request.endpoint in ("static", "catalog.media"):
            return
        if "user_id" in session:
            user = AuthService.get_user(session["user_id"])
            if user and user.is_active():
                g.user = user
            else:
                session.clear()  # suspended accounts lose access on their next click

    @app.before_request
    def check_csrf():
        if request.method == "POST":
            sent = request.form.get("csrf_token", "")
            if not secrets.compare_digest(sent.encode(), session.get("csrf", "").encode()) or not sent:
                abort(400, "Your form expired. Go back, refresh the page and try again.")

    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(32)
        return session["csrf"]

    @app.context_processor
    def shared():
        user = g.get("user")
        return {"user": user, "csrf_token": csrf_token, "TYPES": PROPERTY_TYPES, "PURPOSES": PURPOSES,
                "unread": NotificationService.unread_count(user) if user else 0,
                "saved_ids": FavoriteService.ids_for(user)}

    @app.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'self'"
        return response

    def error_page(code, title, text):
        return render_template("error.html", code=code, title=title, text=text), code

    app.register_error_handler(NotFound, lambda e: error_page(404, "Page not found", "This page or listing does not exist, or it is no longer public."))
    app.register_error_handler(404, lambda e: error_page(404, "Page not found", "This page or listing does not exist, or it is no longer public."))
    app.register_error_handler(Forbidden, lambda e: error_page(403, "No access", "Your account does not have access to this page."))
    app.register_error_handler(403, lambda e: error_page(403, "No access", "Your account does not have access to this page."))
    app.register_error_handler(400, lambda e: error_page(400, "Request not accepted", e.description))
    app.register_error_handler(429, lambda e: error_page(429, "Too many requests", "You opened too many pages in a short time. Wait a minute and try again."))
    app.register_error_handler(413, lambda e: error_page(413, "Upload too large", "The images together must be 45 MB or smaller."))
    app.register_error_handler(500, lambda e: error_page(500, "Something went wrong", "Nothing was saved. Try again in a moment."))
    return app
