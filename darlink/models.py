"""Domain classes. They hold data and the rules that need no database.

These are the entity classes of the UML class diagram.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta

PROPERTY_TYPES = {"apartment": "Apartment", "villa": "Villa", "studio": "Studio",
                  "duplex": "Duplex", "office": "Office", "shop": "Shop"}
PURPOSES = {"sale": "For sale", "rent": "For rent"}
REPORT_REASONS = {"fake": "Fake or misleading listing", "wrong_info": "Wrong price or details",
                  "inappropriate": "Inappropriate content", "duplicate": "Duplicate listing",
                  "other": "Something else"}
VISIT_HOURS = [f"{h:02d}:00" for h in range(9, 18)]  # 09:00 to 17:00


def _pick(cls, row):
    """Build a dataclass from a database row, ignoring extra columns."""
    keys = set(row.keys())
    return cls(**{name: row[name] for name in cls.__dataclass_fields__ if name in keys})


# ---------------------------------------------------------------- users
@dataclass
class User:
    user_id: int
    role: str
    full_name: str
    email: str
    phone: str
    status: str = "active"
    created_at: str = ""

    is_customer = False
    is_publisher = False
    is_admin = False
    home_endpoint = "catalog.home"

    def is_active(self):
        return self.status == "active"

    @staticmethod
    def from_row(row):
        if row is None:
            return None
        cls = {"owner": Owner, "agent": Agent, "customer": Customer, "admin": Admin}[row["role"]]
        return _pick(cls, row)


@dataclass
class Customer(User):
    is_customer = True


@dataclass
class Publisher(User):
    """Anyone who can publish listings: an owner or an agent."""
    is_publisher = True
    home_endpoint = "publisher.dashboard"

    def owns(self, prop):
        return prop.publisher_id == self.user_id


@dataclass
class Owner(Publisher):
    pass


@dataclass
class Agent(Publisher):
    agency_name: str = ""
    license_no: str = ""


@dataclass
class Admin(User):
    is_admin = True
    home_endpoint = "admin.dashboard"


# ---------------------------------------------------------------- property
@dataclass
class Property:
    property_id: int
    publisher_id: int
    title: str
    description: str
    property_type: str
    purpose: str
    city: str
    district: str
    street_address: str
    area_sqm: int
    rooms: int
    bathrooms: int
    price: int
    moderation_status: str
    availability: str
    created_at: str
    updated_at: str
    moderation_note: str = None
    publisher_name: str = ""
    publisher_status: str = "active"
    images: list = field(default_factory=list)
    facilities: list = field(default_factory=list)

    # Changes a publisher may make by hand. 'sold' and 'rented' are only
    # reached by recording a transaction (see TransactionService.record).
    MANUAL_CHANGES = {
        "available": {"reserved", "unavailable"},
        "reserved": {"available", "unavailable"},
        "unavailable": {"available"},
        "rented": {"available"},
        "sold": set(),
    }

    @staticmethod
    def from_row(row):
        return _pick(Property, row)

    def is_public(self):
        return (self.moderation_status == "approved" and self.publisher_status == "active"
                and self.availability != "unavailable")

    def is_bookable(self):
        return self.is_public() and self.availability == "available"

    def can_close_deal(self):
        return self.moderation_status == "approved" and self.availability in ("available", "reserved")

    def allowed_changes(self):
        return self.MANUAL_CHANGES[self.availability]

    @property
    def price_text(self):
        return f"EGP {self.price:,}" + (" / month" if self.purpose == "rent" else "")


# ---------------------------------------------------------------- appointment
@dataclass
class Appointment:
    appointment_id: int
    property_id: int
    customer_id: int
    scheduled_at: str
    message: str
    status: str
    created_at: str
    response_note: str = None
    title: str = ""
    publisher_id: int = 0
    customer_name: str = ""
    customer_phone: str = ""
    publisher_name: str = ""
    publisher_phone: str = ""

    MIN_NOTICE = timedelta(hours=2)
    MAX_AHEAD = timedelta(days=60)

    @staticmethod
    def from_row(row):
        return _pick(Appointment, row)

    @property
    def when(self):
        return datetime.strptime(self.scheduled_at, "%Y-%m-%d %H:%M")

    def is_open(self):
        return self.status in ("pending", "approved")

    def has_passed(self):
        return self.when <= datetime.now()

    @classmethod
    def slot_error(cls, when):
        """Return a message if this date and time cannot be booked, else None."""
        current = datetime.now()
        if when.strftime("%H:%M") not in VISIT_HOURS:
            return "Visits start on the hour between 09:00 and 17:00."
        if when < current + cls.MIN_NOTICE:
            return "Choose a time at least 2 hours from now."
        if when > current + cls.MAX_AHEAD:
            return "Choose a date within the next 60 days."
        return None
