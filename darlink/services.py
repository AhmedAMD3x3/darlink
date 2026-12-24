"""Business logic. Controllers call these services; services talk to the database.

Every rule a user can break raises RuleError with a message that is safe to show.
"""
import os
import re
import secrets
import smtplib
import sqlite3
import time
from collections import deque
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

from flask import current_app, has_request_context, request
from werkzeug.security import check_password_hash, generate_password_hash

from .database import get_db, many, now, one
from .models import (PROPERTY_TYPES, PURPOSES, REPORT_REASONS, Appointment, Property, User)


class RuleError(Exception):
    """A business rule or validation failure. `fields` maps input name -> message."""

    def __init__(self, message, fields=None):
        super().__init__(message)
        self.message = message
        self.fields = fields or {}


class NotFound(Exception):
    pass


class Forbidden(Exception):
    pass


def _raise_if(errors):
    if errors:
        raise RuleError("Please fix the highlighted fields.", errors)


def _whole_number(form, name, low, high, errors, label):
    raw = (form.get(name) or "").replace(",", "").strip()
    if not re.fullmatch(r"\d{1,12}", raw) or not low <= int(raw) <= high:
        errors[name] = f"{label} must be a whole number from {low:,} to {high:,}."
        return None
    return int(raw)


def _text(form, name, low, high, errors, label):
    value = (form.get(name) or "").strip()
    if not low <= len(value) <= high:
        errors[name] = f"{label} must be {low} to {high} characters."
    return value


# ================================================================ supporting services
class RateLimiter:
    """Counts recent page requests per IP address so that one client cannot overload the site."""
    WINDOW = 60  # seconds

    def __init__(self, limit):
        self.limit = limit
        self._hits = {}

    def allow(self, ip):
        current = time.monotonic()
        if len(self._hits) > 10_000:  # forget quiet addresses so memory stays small
            self._hits = {k: v for k, v in self._hits.items() if v and current - v[-1] < self.WINDOW}
        hits = self._hits.setdefault(ip, deque())
        while hits and current - hits[0] >= self.WINDOW:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(current)
        return True


class ActivityLogger:
    @staticmethod
    def log(user_id, action, details=""):
        ip = (request.remote_addr or "") if has_request_context() else ""
        get_db().execute(
            "INSERT INTO activity_logs (user_id, action, details, ip_address, created_at) VALUES (?,?,?,?,?)",
            (user_id, action, details, ip, now()))


class EmailGateway:
    """Sends mail through SMTP when SMTP_HOST is set; otherwise writes to instance/outbox.log."""

    @staticmethod
    def send(to, subject, body):
        host = os.environ.get("SMTP_HOST")
        if not host:
            with open(Path(current_app.instance_path) / "outbox.log", "a", encoding="utf-8") as box:
                box.write(f"[{now()}] to={to} | {subject} | {body}\n")
            return
        msg = EmailMessage()
        msg["From"] = os.environ.get("SMTP_FROM", "no-reply@darlink.example")
        msg["To"], msg["Subject"] = to, subject
        msg.set_content(body)
        try:
            with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=5) as server:
                server.starttls()
                if os.environ.get("SMTP_USER"):
                    server.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
                server.send_message(msg)
        except OSError as error:  # an email failure must never block the main action
            current_app.logger.warning("Email to %s failed: %s", to, error)


class NotificationService:
    @staticmethod
    def notify(user_id, message, link=None):
        get_db().execute(
            "INSERT INTO notifications (user_id, message, link, created_at) VALUES (?,?,?,?)",
            (user_id, message, link, now()))
        user = one("SELECT email FROM users WHERE user_id = ?", (user_id,))
        EmailGateway.send(user["email"], "DarLink update", message)

    @staticmethod
    def list_for(user):
        return many("SELECT * FROM notifications WHERE user_id = ? ORDER BY notification_id DESC LIMIT 50",
                    (user.user_id,))

    @staticmethod
    def unread_count(user):
        return one("SELECT COUNT(*) n FROM notifications WHERE user_id = ? AND is_read = 0",
                   (user.user_id,))["n"]

    @staticmethod
    def mark_all_read(user):
        with get_db() as db:
            db.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (user.user_id,))


# ================================================================ accounts
class AuthService:
    MAX_ATTEMPTS = 5
    LOCK_MINUTES = 15
    _DUMMY_HASH = generate_password_hash("no-such-user")
    USER_SQL = """SELECT u.*, a.agency_name, a.license_no
                  FROM users u LEFT JOIN agent_profiles a ON a.user_id = u.user_id """

    @staticmethod
    def _check_password_rule(password, errors, name="password"):
        if not (8 <= len(password) <= 128 and re.search(r"[A-Za-z]", password) and re.search(r"\d", password)):
            errors[name] = "Use at least 8 characters with a letter and a number."

    @staticmethod
    def _check_contact(form, errors):
        name = _text(form, "full_name", 3, 80, errors, "Full name")
        phone = re.sub(r"[\s-]", "", form.get("phone") or "")
        if not re.fullmatch(r"\+?\d{10,15}", phone):
            errors["phone"] = "Enter a phone number with 10 to 15 digits."
        return name, phone

    @classmethod
    def register(cls, form):
        errors = {}
        role = form.get("role")
        if role not in ("customer", "owner", "agent"):  # 'admin' can never be self-registered
            errors["role"] = "Choose an account type."
        name, phone = cls._check_contact(form, errors)
        email = (form.get("email") or "").strip().lower()
        if len(email) > 120 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s.]+", email):
            errors["email"] = "Enter a valid email address."
        elif one("SELECT 1 FROM users WHERE email = ?", (email,)):
            errors["email"] = "This email already has an account. Log in instead."
        password = form.get("password") or ""
        cls._check_password_rule(password, errors)
        if password != (form.get("confirm") or ""):
            errors["confirm"] = "The two passwords do not match."
        agency = license_no = None
        if role == "agent":
            agency = _text(form, "agency_name", 2, 80, errors, "Agency name")
            license_no = _text(form, "license_no", 4, 30, errors, "License number")
            if one("SELECT 1 FROM agent_profiles WHERE license_no = ?", (license_no,)):
                errors["license_no"] = "This license number is already registered."
        _raise_if(errors)
        with get_db() as db:
            user_id = db.execute(
                "INSERT INTO users (role, full_name, email, phone, password_hash, created_at) VALUES (?,?,?,?,?,?)",
                (role, name, email, phone, generate_password_hash(password), now())).lastrowid
            if role == "agent":
                db.execute("INSERT INTO agent_profiles VALUES (?,?,?)", (user_id, agency, license_no))
            ActivityLogger.log(user_id, "register", f"New {role} account")
        return cls.get_user(user_id)

    @classmethod
    def login(cls, email, password):
        email = (email or "").strip().lower()
        row = one("SELECT * FROM users WHERE email = ?", (email,))
        if row is None:
            check_password_hash(cls._DUMMY_HASH, password or "")  # same response time as a real account
            with get_db():
                ActivityLogger.log(None, "login_failed", "Unknown email")
            raise RuleError("Email or password is incorrect.")
        if row["locked_until"] and row["locked_until"] > now():
            raise RuleError(f"Too many failed attempts. Try again after {row['locked_until'][11:16]}.")
        if not check_password_hash(row["password_hash"], password or ""):
            attempts, locked = row["failed_attempts"] + 1, None
            with get_db() as db:
                db.execute("UPDATE users SET failed_attempts = ? WHERE user_id = ?", (attempts, row["user_id"]))
                ActivityLogger.log(row["user_id"], "login_failed")
                if attempts >= cls.MAX_ATTEMPTS:
                    locked = (datetime.now() + timedelta(minutes=cls.LOCK_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
                    db.execute("UPDATE users SET failed_attempts = 0, locked_until = ? WHERE user_id = ?", (locked, row["user_id"]))
                    ActivityLogger.log(row["user_id"], "account_locked")
            if locked:
                raise RuleError(f"Too many failed attempts. Try again after {locked[11:16]}.")
            raise RuleError("Email or password is incorrect.")
        if row["status"] != "active":
            raise RuleError("This account is suspended. Contact the administrator.")
        with get_db() as db:
            db.execute("UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE user_id = ?", (row["user_id"],))
            ActivityLogger.log(row["user_id"], "login")
        return cls.get_user(row["user_id"])

    @classmethod
    def get_user(cls, user_id):
        return User.from_row(one(cls.USER_SQL + "WHERE u.user_id = ?", (user_id,)))

    @classmethod
    def update_profile(cls, user, form):
        errors = {}
        name, phone = cls._check_contact(form, errors)
        _raise_if(errors)
        with get_db() as db:
            db.execute("UPDATE users SET full_name = ?, phone = ? WHERE user_id = ?", (name, phone, user.user_id))
            ActivityLogger.log(user.user_id, "update_profile")

    @classmethod
    def change_password(cls, user, form):
        errors = {}
        stored = one("SELECT password_hash FROM users WHERE user_id = ?", (user.user_id,))["password_hash"]
        if not check_password_hash(stored, form.get("current") or ""):
            errors["current"] = "The current password is incorrect."
        cls._check_password_rule(form.get("password") or "", errors)
        if form.get("password") != form.get("confirm"):
            errors["confirm"] = "The two passwords do not match."
        _raise_if(errors)
        with get_db() as db:
            db.execute("UPDATE users SET password_hash = ? WHERE user_id = ?",
                       (generate_password_hash(form["password"]), user.user_id))
            ActivityLogger.log(user.user_id, "change_password")


# ================================================================ listings
class ImageStorage:
    """Checks uploaded pictures by content, not by file name, and stores them under random names."""
    MAX_BYTES = 5 * 1024 * 1024
    MAX_IMAGES = 8

    @staticmethod
    def _extension(data):
        if data.startswith(b"\xff\xd8\xff"):
            return ".jpg"
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return ".png"
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return ".webp"
        return None

    @classmethod
    def check(cls, files):
        """Return [(extension, bytes)] or raise RuleError."""
        result = []
        for item in files:
            if not item or not item.filename:
                continue
            data = item.read(cls.MAX_BYTES + 1)
            if len(data) > cls.MAX_BYTES:
                raise RuleError("Please fix the highlighted fields.", {"images": "Each image must be 5 MB or smaller."})
            ext = cls._extension(data)
            if ext is None:
                raise RuleError("Please fix the highlighted fields.", {"images": "Only JPG, PNG and WebP images are accepted."})
            result.append((ext, data))
        return result

    @staticmethod
    def save(ext, data):
        name = secrets.token_hex(16) + ext
        (Path(current_app.config["UPLOADS"]) / name).write_bytes(data)
        return name

    @staticmethod
    def delete(name):
        (Path(current_app.config["UPLOADS"]) / name).unlink(missing_ok=True)


class ListingService:
    PAGE_SIZE = 9
    BASE_SQL = """SELECT p.*, l.city, l.district, u.full_name AS publisher_name, u.status AS publisher_status
                  FROM properties p JOIN locations l ON l.location_id = p.location_id
                  JOIN users u ON u.user_id = p.publisher_id """
    PUBLIC = "p.moderation_status = 'approved' AND u.status = 'active' AND p.availability <> 'unavailable'"
    SORTS = {"newest": "p.created_at DESC, p.property_id DESC", "price_low": "p.price", "price_high": "p.price DESC",
             "largest": "p.area_sqm DESC"}

    # ---- reading
    @staticmethod
    def _load(rows):
        """Turn rows into Property objects with their images and facilities (2 extra queries, not 2 per row)."""
        props = [Property.from_row(r) for r in rows]
        by_id = {p.property_id: p for p in props}
        if by_id:
            marks = ",".join("?" * len(by_id))
            for r in many(f"SELECT * FROM property_images WHERE property_id IN ({marks}) ORDER BY sort_order, image_id", list(by_id)):
                by_id[r["property_id"]].images.append(r["file_name"])
            for r in many(f"""SELECT pf.property_id, f.name FROM property_facilities pf JOIN facilities f
                              ON f.facility_id = pf.facility_id WHERE pf.property_id IN ({marks}) ORDER BY f.name""", list(by_id)):
                by_id[r["property_id"]].facilities.append(r["name"])
        return props

    @classmethod
    def get(cls, property_id):
        rows = many(cls.BASE_SQL + "WHERE p.property_id = ?", (property_id,))
        if not rows:
            raise NotFound()
        return cls._load(rows)[0]

    @classmethod
    def get_visible(cls, property_id, user):
        """A public listing, or any listing when the viewer is its publisher or an admin."""
        prop = cls.get(property_id)
        if prop.is_public() or (user and (user.is_admin or (user.is_publisher and user.owns(prop)))):
            return prop
        raise NotFound()

    @classmethod
    def get_owned(cls, property_id, publisher):
        prop = cls.get(property_id)
        if not publisher.owns(prop):
            raise Forbidden()
        return prop

    @classmethod
    def search(cls, filters, page=1):
        where, args = [cls.PUBLIC], []

        def number(name):
            raw = (filters.get(name) or "").replace(",", "").strip()
            if not raw:
                return None
            if not re.fullmatch(r"\d{1,12}", raw):
                raise RuleError("Prices and rooms must be whole numbers.", {name: "Whole numbers only."})
            return int(raw)

        low, high, rooms = number("min_price"), number("max_price"), number("rooms")
        if low is not None and high is not None and low > high:
            raise RuleError("The minimum price is higher than the maximum price.",
                            {"min_price": "Must not exceed the maximum."})
        keyword = (filters.get("q") or "").strip()[:80]
        if keyword:
            safe = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("(l.city LIKE ? ESCAPE '\\' OR l.district LIKE ? ESCAPE '\\' OR p.title LIKE ? ESCAPE '\\')")
            args += [f"%{safe}%"] * 3
        for name, allowed, column in (("purpose", PURPOSES, "p.purpose"), ("type", PROPERTY_TYPES, "p.property_type")):
            if filters.get(name) in allowed:
                where.append(f"{column} = ?")
                args.append(filters.get(name))
        if filters.get("city"):
            where.append("l.city = ?")
            args.append(filters.get("city"))
        for value, clause in ((low, "p.price >= ?"), (high, "p.price <= ?"), (rooms, "p.rooms >= ?")):
            if value is not None:
                where.append(clause)
                args.append(value)
        for facility in filters.getlist("facility")[:20]:
            where.append("""EXISTS (SELECT 1 FROM property_facilities pf JOIN facilities f ON f.facility_id = pf.facility_id
                            WHERE pf.property_id = p.property_id AND f.name = ?)""")
            args.append(facility)
        if filters.get("available") == "1":
            where.append("p.availability = 'available'")
        condition = "WHERE " + " AND ".join(where)
        total = one(f"""SELECT COUNT(*) n FROM properties p JOIN locations l ON l.location_id = p.location_id
                        JOIN users u ON u.user_id = p.publisher_id {condition}""", args)["n"]
        pages = max(1, -(-total // cls.PAGE_SIZE))
        page = min(max(1, page), pages)
        order = cls.SORTS.get(filters.get("sort"), cls.SORTS["newest"])
        rows = many(f"{cls.BASE_SQL} {condition} ORDER BY {order} LIMIT ? OFFSET ?",
                    args + [cls.PAGE_SIZE, (page - 1) * cls.PAGE_SIZE])
        return {"items": cls._load(rows), "total": total, "page": page, "pages": pages}

    @classmethod
    def list_for_publisher(cls, publisher):
        return cls._load(many(cls.BASE_SQL + "WHERE p.publisher_id = ? ORDER BY p.updated_at DESC, p.property_id DESC",
                              (publisher.user_id,)))

    @staticmethod
    def cities():
        return [r["city"] for r in many("SELECT DISTINCT city FROM locations ORDER BY city")]

    @staticmethod
    def facilities():
        return [r["name"] for r in many("SELECT name FROM facilities ORDER BY name")]

    # ---- writing
    @classmethod
    def _validate(cls, form):
        errors = {}
        data = {
            "title": _text(form, "title", 8, 100, errors, "Title"),
            "description": _text(form, "description", 30, 3000, errors, "Description"),
            "street_address": _text(form, "street_address", 5, 150, errors, "Street address"),
            "city": _text(form, "city", 2, 50, errors, "City"),
            "district": _text(form, "district", 2, 50, errors, "District"),
            "area_sqm": _whole_number(form, "area_sqm", 10, 100_000, errors, "Size"),
            "rooms": _whole_number(form, "rooms", 0, 50, errors, "Rooms"),
            "bathrooms": _whole_number(form, "bathrooms", 0, 50, errors, "Bathrooms"),
            "price": _whole_number(form, "price", 1, 10_000_000_000, errors, "Price"),
            "property_type": form.get("property_type"),
            "purpose": form.get("purpose"),
        }
        if data["property_type"] not in PROPERTY_TYPES:
            errors["property_type"] = "Choose a property type."
        if data["purpose"] not in PURPOSES:
            errors["purpose"] = "Choose sale or rent."
        return data, errors

    @staticmethod
    def _location_id(db, city, district):
        db.execute("INSERT OR IGNORE INTO locations (city, district) VALUES (?,?)", (city, district))
        return db.execute("SELECT location_id FROM locations WHERE city = ? AND district = ?", (city, district)).fetchone()[0]

    @staticmethod
    def _set_facilities(db, property_id, names):
        db.execute("DELETE FROM property_facilities WHERE property_id = ?", (property_id,))
        for name in set(names):
            db.execute("""INSERT INTO property_facilities (property_id, facility_id)
                          SELECT ?, facility_id FROM facilities WHERE name = ?""", (property_id, name))

    @staticmethod
    def _add_images(db, property_id, pictures, start):
        for i, (ext, data) in enumerate(pictures):
            db.execute("INSERT INTO property_images (property_id, file_name, sort_order) VALUES (?,?,?)",
                       (property_id, ImageStorage.save(ext, data), start + i))

    @classmethod
    def _collect(cls, form, files, kept):
        """Validate the form and the pictures together so the user sees every error at once."""
        data, errors = cls._validate(form)
        pictures = []
        try:
            pictures = ImageStorage.check(files)
            if not 1 <= len(pictures) + kept <= ImageStorage.MAX_IMAGES:
                errors["images"] = f"Add 1 to {ImageStorage.MAX_IMAGES} images."
        except RuleError as error:
            errors.update(error.fields)
        _raise_if(errors)
        return data, pictures

    @classmethod
    def publish(cls, publisher, form, files):
        data, pictures = cls._collect(form, files, kept=0)
        with get_db() as db:
            property_id = db.execute(
                """INSERT INTO properties (publisher_id, location_id, title, description, property_type, purpose,
                   street_address, area_sqm, rooms, bathrooms, price, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (publisher.user_id, cls._location_id(db, data["city"], data["district"]), data["title"],
                 data["description"], data["property_type"], data["purpose"], data["street_address"], data["area_sqm"],
                 data["rooms"], data["bathrooms"], data["price"], now(), now())).lastrowid
            cls._set_facilities(db, property_id, form.getlist("facility"))
            cls._add_images(db, property_id, pictures, 0)
            ActivityLogger.log(publisher.user_id, "publish_listing", f"#{property_id} {data['title']}")
        return property_id

    @classmethod
    def update(cls, publisher, property_id, form, files):
        prop = cls.get_owned(property_id, publisher)
        if prop.moderation_status == "removed" or prop.availability == "sold":
            raise RuleError("This listing is closed and can no longer be edited.")
        dropped = [n for n in form.getlist("remove_image") if n in prop.images]
        data, pictures = cls._collect(form, files, kept=len(prop.images) - len(dropped))
        with get_db() as db:
            db.execute(
                """UPDATE properties SET location_id=?, title=?, description=?, property_type=?, purpose=?,
                   street_address=?, area_sqm=?, rooms=?, bathrooms=?, price=?, moderation_status='pending',
                   moderation_note=NULL, updated_at=? WHERE property_id=?""",
                (cls._location_id(db, data["city"], data["district"]), data["title"], data["description"],
                 data["property_type"], data["purpose"], data["street_address"], data["area_sqm"], data["rooms"],
                 data["bathrooms"], data["price"], now(), property_id))
            cls._set_facilities(db, property_id, form.getlist("facility"))
            for name in dropped:
                db.execute("DELETE FROM property_images WHERE file_name = ?", (name,))
            cls._add_images(db, property_id, pictures, len(prop.images))
            ActivityLogger.log(publisher.user_id, "edit_listing", f"#{property_id} {data['title']}")
        for name in dropped:
            ImageStorage.delete(name)

    @classmethod
    def remove(cls, publisher, property_id):
        prop = cls.get_owned(property_id, publisher)
        with get_db() as db:
            cls.take_down(db, prop, "The listing was removed by its publisher.")
            ActivityLogger.log(publisher.user_id, "remove_listing", f"#{property_id} {prop.title}")

    @staticmethod
    def take_down(db, prop, note):
        """Hide a listing for good, keep its history, and cancel its open visits."""
        db.execute("UPDATE properties SET moderation_status='removed', moderation_note=?, updated_at=? WHERE property_id=?",
                   (note, now(), prop.property_id))
        AppointmentService.cancel_open(db, prop, "The property is no longer listed.")

    @classmethod
    def change_availability(cls, publisher, property_id, new_status):
        prop = cls.get_owned(property_id, publisher)
        if prop.moderation_status == "removed" or new_status not in prop.allowed_changes():
            raise RuleError(f"You cannot change this listing from {prop.availability} to {new_status}.")
        with get_db() as db:
            db.execute("UPDATE properties SET availability=?, updated_at=? WHERE property_id=?",
                       (new_status, now(), property_id))
            if new_status == "unavailable":
                AppointmentService.cancel_open(db, prop, "The property is currently unavailable.")
            ActivityLogger.log(publisher.user_id, "change_availability", f"#{property_id}: {prop.availability} -> {new_status}")


class FavoriteService:
    @staticmethod
    def toggle(customer, property_id):
        """Save or unsave a listing. Returns True when it is now saved."""
        with get_db() as db:
            if db.execute("DELETE FROM favorites WHERE customer_id=? AND property_id=?",
                          (customer.user_id, property_id)).rowcount:
                return False
            ListingService.get_visible(property_id, customer)
            db.execute("INSERT INTO favorites VALUES (?,?,?)", (customer.user_id, property_id, now()))
            return True

    @staticmethod
    def ids_for(user):
        if not user or not user.is_customer:
            return set()
        return {r["property_id"] for r in many("SELECT property_id FROM favorites WHERE customer_id=?", (user.user_id,))}

    @staticmethod
    def list_for(customer):
        return ListingService._load(many(
            ListingService.BASE_SQL + f"""JOIN favorites f ON f.property_id = p.property_id
            WHERE f.customer_id = ? AND {ListingService.PUBLIC} ORDER BY f.saved_at DESC""", (customer.user_id,)))


# ================================================================ appointments
class AppointmentService:
    BASE_SQL = """SELECT a.*, p.title, p.publisher_id, c.full_name AS customer_name, c.phone AS customer_phone,
                  o.full_name AS publisher_name, o.phone AS publisher_phone
                  FROM appointments a JOIN properties p ON p.property_id = a.property_id
                  JOIN users c ON c.user_id = a.customer_id JOIN users o ON o.user_id = p.publisher_id """

    @classmethod
    def _get(cls, appointment_id):
        row = one(cls.BASE_SQL + "WHERE a.appointment_id = ?", (appointment_id,))
        if row is None:
            raise NotFound()
        return Appointment.from_row(row)

    @staticmethod
    def _slot_taken(property_id, slot):
        return one("SELECT 1 FROM appointments WHERE property_id=? AND scheduled_at=? AND status='approved'",
                   (property_id, slot)) is not None

    @classmethod
    def request(cls, customer, property_id, form):
        prop = ListingService.get_visible(property_id, customer)
        if not prop.is_bookable():
            raise RuleError("This property is not open for visits right now.")
        if one("""SELECT 1 FROM appointments WHERE property_id=? AND customer_id=? AND status IN ('pending','approved')""",
               (property_id, customer.user_id)):
            raise RuleError("You already have an open visit request for this property.")
        errors = {}
        slot = f"{form.get('date', '')} {form.get('time', '')}"
        try:
            problem = Appointment.slot_error(datetime.strptime(slot, "%Y-%m-%d %H:%M"))
        except ValueError:
            problem = "Choose a date and a time."
        if problem:
            errors["date"] = problem
        elif cls._slot_taken(property_id, slot):
            errors["date"] = "This time is already booked. Choose another one."
        message = (form.get("message") or "").strip()
        if len(message) > 500:
            errors["message"] = "Keep the message under 500 characters."
        _raise_if(errors)
        with get_db() as db:
            try:
                db.execute("""INSERT INTO appointments (property_id, customer_id, scheduled_at, message, created_at)
                              VALUES (?,?,?,?,?)""", (property_id, customer.user_id, slot, message, now()))
            except sqlite3.IntegrityError:  # two clicks at the same moment: the database index decides
                raise RuleError("You already have an open visit request for this property.") from None
            NotificationService.notify(prop.publisher_id, f"{customer.full_name} asked to visit “{prop.title}” on {slot}.", "/publisher/requests")
            ActivityLogger.log(customer.user_id, "request_visit", f"#{property_id} on {slot}")

    @classmethod
    def list_for_customer(cls, customer):
        cls._complete_past()
        return [Appointment.from_row(r) for r in many(
            cls.BASE_SQL + "WHERE a.customer_id=? ORDER BY a.scheduled_at DESC", (customer.user_id,))]

    @classmethod
    def list_for_publisher(cls, publisher):
        cls._complete_past()
        return [Appointment.from_row(r) for r in many(
            cls.BASE_SQL + "WHERE p.publisher_id=? ORDER BY a.status='pending' DESC, a.scheduled_at DESC", (publisher.user_id,))]

    @staticmethod
    def _complete_past():
        """Approved visits whose time has passed become completed; unanswered ones lapse."""
        current = datetime.now().strftime("%Y-%m-%d %H:%M")
        with get_db() as db:
            db.execute("UPDATE appointments SET status='completed' WHERE status='approved' AND scheduled_at <= ?", (current,))
            db.execute("""UPDATE appointments SET status='cancelled', response_note='Not answered in time.'
                          WHERE status='pending' AND scheduled_at <= ?""", (current,))

    @classmethod
    def respond(cls, publisher, appointment_id, decision, note=""):
        visit = cls._get(appointment_id)
        if visit.publisher_id != publisher.user_id:
            raise Forbidden()
        if visit.status != "pending" or visit.has_passed():
            raise RuleError("This request is no longer waiting for an answer.")
        if decision not in ("approved", "rejected"):
            raise RuleError("Choose approve or reject.")
        if decision == "approved" and cls._slot_taken(visit.property_id, visit.scheduled_at):
            raise RuleError("You already approved another visit at this time. Reject this one or free the slot.")
        note = (note or "").strip()[:300]
        with get_db() as db:
            try:
                db.execute("UPDATE appointments SET status=?, response_note=? WHERE appointment_id=?", (decision, note or None, appointment_id))
            except sqlite3.IntegrityError:  # another visit was approved for this slot at the same moment
                raise RuleError("You already approved another visit at this time.") from None
            NotificationService.notify(visit.customer_id, f"Your visit to “{visit.title}” on {visit.scheduled_at} was {decision}."
                                       + (f" Note: {note}" if note else ""), "/visits")
            ActivityLogger.log(publisher.user_id, f"visit_{decision}", f"Appointment #{appointment_id}")

    @classmethod
    def cancel(cls, customer, appointment_id):
        visit = cls._get(appointment_id)
        if visit.customer_id != customer.user_id:
            raise Forbidden()
        if not visit.is_open() or visit.has_passed():
            raise RuleError("This visit can no longer be cancelled.")
        with get_db() as db:
            db.execute("UPDATE appointments SET status='cancelled' WHERE appointment_id=?", (appointment_id,))
            NotificationService.notify(visit.publisher_id, f"{customer.full_name} cancelled the visit to “{visit.title}” on {visit.scheduled_at}.", "/publisher/requests")
            ActivityLogger.log(customer.user_id, "cancel_visit", f"Appointment #{appointment_id}")

    @classmethod
    def list_all(cls, status="open"):
        """Visits for administrators. 'open' means pending or approved."""
        cls._complete_past()
        return [Appointment.from_row(r) for r in many(
            cls.BASE_SQL + """WHERE (? = 'all' OR a.status = ? OR (? = 'open' AND a.status IN ('pending','approved')))
                              ORDER BY a.scheduled_at DESC LIMIT 200""", (status, status, status))]

    @classmethod
    def cancel_by_admin(cls, admin, appointment_id, reason):
        visit = cls._get(appointment_id)
        if not visit.is_open() or visit.has_passed():
            raise RuleError("This visit can no longer be cancelled.")
        reason = (reason or "").strip()[:300]
        if not reason:
            raise RuleError("Write a reason for cancelling the visit.")
        with get_db() as db:
            db.execute("UPDATE appointments SET status='cancelled', response_note=? WHERE appointment_id=?", (reason, appointment_id))
            text = f"The visit to “{visit.title}” on {visit.scheduled_at} was cancelled by an administrator. Reason: {reason}"
            NotificationService.notify(visit.customer_id, text, "/visits")
            NotificationService.notify(visit.publisher_id, text, "/publisher/requests")
            ActivityLogger.log(admin.user_id, "cancel_visit", f"Appointment #{appointment_id} by administrator")

    @staticmethod
    def cancel_open(db, prop, reason):
        for row in db.execute("""SELECT appointment_id, customer_id, scheduled_at FROM appointments
                                 WHERE property_id=? AND status IN ('pending','approved')""", (prop.property_id,)).fetchall():
            db.execute("UPDATE appointments SET status='cancelled', response_note=? WHERE appointment_id=?", (reason, row["appointment_id"]))
            NotificationService.notify(row["customer_id"], f"Your visit to “{prop.title}” on {row['scheduled_at']} was cancelled. {reason}", "/visits")


# ================================================================ transactions
class TransactionService:
    @staticmethod
    def eligible_customers(property_id):
        """Only customers who had an approved or completed visit can close a deal."""
        return many("""SELECT DISTINCT u.user_id, u.full_name FROM appointments a JOIN users u ON u.user_id = a.customer_id
                       WHERE a.property_id=? AND a.status IN ('approved','completed') ORDER BY u.full_name""", (property_id,))

    @classmethod
    def record(cls, publisher, property_id, form):
        prop = ListingService.get_owned(property_id, publisher)
        if not prop.can_close_deal():
            raise RuleError("Only an approved listing that is available or reserved can be closed.")
        errors = {}
        amount = _whole_number(form, "amount", 1, 10_000_000_000, errors, "Amount")
        eligible = {str(r["user_id"]) for r in cls.eligible_customers(property_id)}
        if form.get("customer_id") not in eligible:
            errors["customer_id"] = "Choose a customer who visited this property."
        start = end = None
        if prop.purpose == "rent":
            try:
                start, end = date.fromisoformat(form.get("lease_start", "")), date.fromisoformat(form.get("lease_end", ""))
                if end <= start:
                    errors["lease_end"] = "The lease must end after it starts."
            except ValueError:
                errors["lease_start"] = "Enter the lease start and end dates."
        _raise_if(errors)
        kind, status = ("rental", "rented") if prop.purpose == "rent" else ("sale", "sold")
        with get_db() as db:
            saved = db.execute("""INSERT INTO transactions (property_id, customer_id, transaction_type, amount, lease_start, lease_end, recorded_at)
                          VALUES (?,?,?,?,?,?,?)""", (property_id, int(form["customer_id"]), kind, amount,
                                                     start and start.isoformat(), end and end.isoformat(), now()))
            db.execute("UPDATE properties SET availability=?, updated_at=? WHERE property_id=?", (status, now(), property_id))
            AppointmentService.cancel_open(db, prop, f"The property was {status}.")
            NotificationService.notify(int(form["customer_id"]), f"The {kind} of “{prop.title}” was recorded for EGP {amount:,}. Open the receipt.", f"/receipt/{saved.lastrowid}")
            ActivityLogger.log(publisher.user_id, "record_transaction", f"#{property_id} {kind} EGP {amount:,}")

    @staticmethod
    def get_receipt(user, transaction_id):
        """The receipt of a deal. Only its customer, its publisher and administrators may open it."""
        row = one("""SELECT t.*, p.title, p.street_address, p.publisher_id, l.city, l.district,
                     c.full_name AS customer_name, o.full_name AS publisher_name
                     FROM transactions t JOIN properties p ON p.property_id = t.property_id
                     JOIN locations l ON l.location_id = p.location_id
                     JOIN users c ON c.user_id = t.customer_id JOIN users o ON o.user_id = p.publisher_id
                     WHERE t.transaction_id = ?""", (transaction_id,))
        if row is None:
            raise NotFound()
        if not user.is_admin and user.user_id not in (row["customer_id"], row["publisher_id"]):
            raise Forbidden()
        return {**dict(row), "receipt_no": f"DL-{row['recorded_at'][:4]}-{transaction_id:05d}"}

    @staticmethod
    def latest_for_publisher(publisher):
        """Maps each closed property to its newest transaction, for the receipt links."""
        return {r["property_id"]: r["transaction_id"] for r in many(
            """SELECT t.property_id, MAX(t.transaction_id) AS transaction_id FROM transactions t
               JOIN properties p ON p.property_id = t.property_id WHERE p.publisher_id=? GROUP BY t.property_id""", (publisher.user_id,))}

    @staticmethod
    def list_all():
        return many("""SELECT t.*, p.title, c.full_name AS customer_name, o.full_name AS publisher_name
                       FROM transactions t JOIN properties p ON p.property_id = t.property_id
                       JOIN users c ON c.user_id = t.customer_id JOIN users o ON o.user_id = p.publisher_id
                       ORDER BY t.transaction_id DESC LIMIT 200""")


# ================================================================ reports
class ReportService:
    @staticmethod
    def submit(user, property_id, form):
        prop = ListingService.get_visible(property_id, user)
        if user.is_publisher and user.owns(prop):
            raise RuleError("You cannot report your own listing.")
        if one("SELECT 1 FROM reports WHERE property_id=? AND reporter_id=? AND status='open'", (property_id, user.user_id)):
            raise RuleError("You already reported this listing. An administrator will review it.")
        errors = {}
        if form.get("reason") not in REPORT_REASONS:
            errors["reason"] = "Choose a reason."
        details = _text(form, "details", 10, 1000, errors, "Details")
        _raise_if(errors)
        with get_db() as db:
            db.execute("INSERT INTO reports (property_id, reporter_id, reason, details, created_at) VALUES (?,?,?,?,?)",
                       (property_id, user.user_id, form["reason"], details, now()))
            for admin in many("SELECT user_id FROM users WHERE role='admin' AND status='active'"):
                NotificationService.notify(admin["user_id"], f"New report on “{prop.title}”.", "/admin/reports")
            ActivityLogger.log(user.user_id, "report_listing", f"#{property_id}: {form['reason']}")

    @staticmethod
    def list_all(status="open"):
        return many("""SELECT r.*, p.title, u.full_name AS reporter_name FROM reports r
                       JOIN properties p ON p.property_id = r.property_id JOIN users u ON u.user_id = r.reporter_id
                       WHERE (? = 'all' OR r.status = ?) ORDER BY r.report_id DESC LIMIT 200""", (status, status))

    @staticmethod
    def resolve(admin, report_id, decision):
        """decision: 'remove' takes the listing down, 'dismiss' keeps it."""
        row = one("SELECT * FROM reports WHERE report_id=?", (report_id,))
        if row is None:
            raise NotFound()
        if row["status"] != "open":
            raise RuleError("This report was already handled.")
        if decision not in ("remove", "dismiss"):
            raise RuleError("Choose remove or dismiss.")
        prop = ListingService.get(row["property_id"])
        with get_db() as db:
            if decision == "remove":
                ListingService.take_down(db, prop, "Removed after a user report.")
                NotificationService.notify(prop.publisher_id, f"“{prop.title}” was removed after a user report.", "/publisher")
                # every other open report on the same listing is settled too
                affected = db.execute("SELECT report_id, reporter_id FROM reports WHERE property_id=? AND status='open'", (prop.property_id,)).fetchall()
                new_status, text = "resolved", "The listing you reported was removed. Thank you."
            else:
                affected, new_status, text = [row], "dismissed", "We reviewed your report and kept the listing."
            for item in affected:
                db.execute("UPDATE reports SET status=?, handled_by=?, handled_at=? WHERE report_id=?",
                           (new_status, admin.user_id, now(), item["report_id"]))
                NotificationService.notify(item["reporter_id"], text)
            ActivityLogger.log(admin.user_id, f"report_{new_status}", f"Report #{report_id} on listing #{prop.property_id}")


# ================================================================ administration
class AdminService:
    @staticmethod
    def dashboard():
        def count(sql):
            return one(sql)["n"]
        return {
            "users": count("SELECT COUNT(*) n FROM users WHERE role <> 'admin'"),
            "active_listings": count("SELECT COUNT(*) n FROM properties WHERE moderation_status='approved'"),
            "pending_listings": count("SELECT COUNT(*) n FROM properties WHERE moderation_status='pending'"),
            "open_reports": count("SELECT COUNT(*) n FROM reports WHERE status='open'"),
            "visits": count("SELECT COUNT(*) n FROM appointments"),
            "sales": count("SELECT COALESCE(SUM(amount),0) n FROM transactions WHERE transaction_type='sale'"),
            "rentals": count("SELECT COUNT(*) n FROM transactions WHERE transaction_type='rental'"),
        }

    @staticmethod
    def list_users(q="", role=""):
        safe = q.strip()[:80].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return many("""SELECT u.*, (SELECT COUNT(*) FROM properties p WHERE p.publisher_id = u.user_id) AS listings
                       FROM users u WHERE (u.full_name LIKE ? ESCAPE '\\' OR u.email LIKE ? ESCAPE '\\')
                       AND (? = '' OR u.role = ?) ORDER BY u.user_id DESC LIMIT 200""", (f"%{safe}%", f"%{safe}%", role, role))

    @staticmethod
    def set_user_status(admin, user_id, status):
        target = AuthService.get_user(user_id)
        if target is None:
            raise NotFound()
        if target.is_admin:
            raise RuleError("Administrator accounts cannot be suspended here.")
        if status not in ("active", "suspended") or status == target.status:
            raise RuleError("Nothing to change for this account.")
        with get_db() as db:
            db.execute("UPDATE users SET status=? WHERE user_id=?", (status, user_id))
            ActivityLogger.log(admin.user_id, "suspend_user" if status == "suspended" else "reactivate_user", target.email)

    @staticmethod
    def list_listings(status="pending"):
        return ListingService._load(many(
            ListingService.BASE_SQL + "WHERE (? = 'all' OR p.moderation_status = ?) ORDER BY p.updated_at DESC LIMIT 200", (status, status)))

    @staticmethod
    def moderate(admin, property_id, decision, note=""):
        prop = ListingService.get(property_id)
        note = (note or "").strip()[:300]
        allowed = {"approved": ("pending", "rejected"), "rejected": ("pending",), "removed": ("pending", "approved", "rejected")}
        if prop.moderation_status not in allowed.get(decision, ()):
            raise RuleError(f"A listing that is {prop.moderation_status} cannot be {decision}.")
        if decision != "approved" and len(note) < 5:
            raise RuleError("Give the publisher a reason (at least 5 characters).")
        with get_db() as db:
            if decision == "removed":
                ListingService.take_down(db, prop, note)
            else:
                db.execute("UPDATE properties SET moderation_status=?, moderation_note=?, updated_at=? WHERE property_id=?",
                           (decision, note or None, now(), property_id))
            NotificationService.notify(prop.publisher_id, f"“{prop.title}” was {decision}." + (f" Reason: {note}" if note else ""), "/publisher")
            ActivityLogger.log(admin.user_id, f"listing_{decision}", f"#{property_id} {prop.title}")

    @staticmethod
    def activity(action=""):
        return many("""SELECT l.*, u.full_name, u.role FROM activity_logs l LEFT JOIN users u ON u.user_id = l.user_id
                       WHERE (? = '' OR l.action = ?) ORDER BY l.log_id DESC LIMIT 200""", (action, action))

    @staticmethod
    def activity_types():
        return [r["action"] for r in many("SELECT DISTINCT action FROM activity_logs ORDER BY action")]
