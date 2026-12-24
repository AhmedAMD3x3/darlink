"""Entry point for Vercel. The disk there is read-only except /tmp, so the
sample database is created in /tmp and starts again when the server restarts."""
import os
import tempfile
import time
from pathlib import Path

from werkzeug.middleware.proxy_fix import ProxyFix

from darlink import create_app, database
from darlink.seed import seed

os.environ["TZ"] = "Africa/Cairo"
time.tzset()

if os.environ.get("VERCEL") and not os.environ.get("SECRET_KEY"):
    raise RuntimeError("Set the SECRET_KEY environment variable in Vercel.")

app = create_app(Path(tempfile.gettempdir()) / "darlink")
if os.environ.get("SECRET_KEY"):
    app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]
app.config["SESSION_COOKIE_SECURE"] = bool(os.environ.get("VERCEL"))
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

con = database.connect(app.config["DATABASE"])
is_empty = con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
con.close()
if is_empty:
    seed(app.config["DATABASE"], app.config["UPLOADS"])
