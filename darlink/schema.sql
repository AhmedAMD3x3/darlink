-- DarLink database schema (SQLite 3)
-- 13 tables. Many-to-many relationships are resolved by
-- property_facilities (Property <-> Facility) and favorites (Customer <-> Property).

CREATE TABLE users (
    user_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    role            TEXT    NOT NULL CHECK (role IN ('owner','agent','customer','admin')),
    full_name       TEXT    NOT NULL,
    email           TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    phone           TEXT    NOT NULL,
    password_hash   TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended')),
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    TEXT,
    created_at      TEXT    NOT NULL
);

-- 1:1 with users, only for role = 'agent'
CREATE TABLE agent_profiles (
    user_id     INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    agency_name TEXT NOT NULL,
    license_no  TEXT NOT NULL UNIQUE
);

CREATE TABLE locations (
    location_id INTEGER PRIMARY KEY AUTOINCREMENT,
    city        TEXT NOT NULL,
    district    TEXT NOT NULL,
    UNIQUE (city, district)
);

CREATE TABLE properties (
    property_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    publisher_id      INTEGER NOT NULL REFERENCES users(user_id),
    location_id       INTEGER NOT NULL REFERENCES locations(location_id),
    title             TEXT    NOT NULL,
    description       TEXT    NOT NULL,
    property_type     TEXT    NOT NULL CHECK (property_type IN ('apartment','villa','studio','duplex','office','shop')),
    purpose           TEXT    NOT NULL CHECK (purpose IN ('sale','rent')),
    street_address    TEXT    NOT NULL,
    area_sqm          INTEGER NOT NULL CHECK (area_sqm BETWEEN 10 AND 100000),
    rooms             INTEGER NOT NULL CHECK (rooms BETWEEN 0 AND 50),
    bathrooms         INTEGER NOT NULL CHECK (bathrooms BETWEEN 0 AND 50),
    price             INTEGER NOT NULL CHECK (price > 0),
    moderation_status TEXT    NOT NULL DEFAULT 'pending'
                      CHECK (moderation_status IN ('pending','approved','rejected','removed')),
    moderation_note   TEXT,
    availability      TEXT    NOT NULL DEFAULT 'available'
                      CHECK (availability IN ('available','reserved','sold','rented','unavailable')),
    created_at        TEXT    NOT NULL,
    updated_at        TEXT    NOT NULL
);

CREATE TABLE property_images (
    image_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    property_id INTEGER NOT NULL REFERENCES properties(property_id) ON DELETE CASCADE,
    file_name   TEXT    NOT NULL UNIQUE,
    sort_order  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE facilities (
    facility_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE
);

CREATE TABLE property_facilities (
    property_id INTEGER NOT NULL REFERENCES properties(property_id) ON DELETE CASCADE,
    facility_id INTEGER NOT NULL REFERENCES facilities(facility_id),
    PRIMARY KEY (property_id, facility_id)
);

CREATE TABLE favorites (
    customer_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    property_id INTEGER NOT NULL REFERENCES properties(property_id) ON DELETE CASCADE,
    saved_at    TEXT    NOT NULL,
    PRIMARY KEY (customer_id, property_id)
);

CREATE TABLE appointments (
    appointment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    property_id    INTEGER NOT NULL REFERENCES properties(property_id),
    customer_id    INTEGER NOT NULL REFERENCES users(user_id),
    scheduled_at   TEXT    NOT NULL,
    message        TEXT    NOT NULL DEFAULT '',
    status         TEXT    NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending','approved','rejected','cancelled','completed')),
    response_note  TEXT,
    created_at     TEXT    NOT NULL
);
-- Two visits can never be approved for the same property at the same time.
CREATE UNIQUE INDEX ux_approved_slot ON appointments(property_id, scheduled_at) WHERE status = 'approved';
-- A customer has at most one open request per property.
CREATE UNIQUE INDEX ux_open_request ON appointments(property_id, customer_id) WHERE status IN ('pending','approved');

CREATE TABLE transactions (
    transaction_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    property_id      INTEGER NOT NULL REFERENCES properties(property_id),
    customer_id      INTEGER NOT NULL REFERENCES users(user_id),
    transaction_type TEXT    NOT NULL CHECK (transaction_type IN ('sale','rental')),
    amount           INTEGER NOT NULL CHECK (amount > 0),
    lease_start      TEXT,
    lease_end        TEXT,
    recorded_at      TEXT    NOT NULL,
    CHECK (transaction_type = 'sale' OR (lease_start IS NOT NULL AND lease_end > lease_start))
);

CREATE TABLE reports (
    report_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    property_id INTEGER NOT NULL REFERENCES properties(property_id),
    reporter_id INTEGER NOT NULL REFERENCES users(user_id),
    reason      TEXT    NOT NULL CHECK (reason IN ('fake','wrong_info','inappropriate','duplicate','other')),
    details     TEXT    NOT NULL,
    status      TEXT    NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved','dismissed')),
    handled_by  INTEGER REFERENCES users(user_id),
    created_at  TEXT    NOT NULL,
    handled_at  TEXT
);
CREATE UNIQUE INDEX ux_open_report ON reports(property_id, reporter_id) WHERE status = 'open';

CREATE TABLE notifications (
    notification_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    message         TEXT    NOT NULL,
    link            TEXT,
    is_read         INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0,1)),
    created_at      TEXT    NOT NULL
);

CREATE TABLE activity_logs (
    log_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER REFERENCES users(user_id),
    action     TEXT    NOT NULL,
    details    TEXT    NOT NULL DEFAULT '',
    ip_address TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL
);

CREATE INDEX ix_properties_search ON properties(moderation_status, availability, purpose, property_type, price);
CREATE INDEX ix_properties_publisher ON properties(publisher_id);
CREATE INDEX ix_appointments_customer ON appointments(customer_id);
CREATE INDEX ix_notifications_user ON notifications(user_id, is_read);
CREATE INDEX ix_logs_created ON activity_logs(created_at);
