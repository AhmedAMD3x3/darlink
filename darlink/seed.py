"""Sample data for the demo. Dates are set relative to today, so the demo never looks old."""
import shutil
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from werkzeug.security import generate_password_hash

from .database import connect

DEMO_PASSWORD = "Demo1234"
PICTURES = Path(__file__).resolve().parent.parent / "seed_images"

USERS = [  # role, name, email, phone, agency, license
    ("admin", "Salma Adel", "admin@darlink.example", "01000000001", None, None),
    ("owner", "Hossam Fathy", "owner@darlink.example", "01000000002", None, None),
    ("agent", "Nadine Samir", "agent@darlink.example", "01000000003", "Corniche Realty", "RE-20418"),
    ("customer", "Youssef Kamal", "customer@darlink.example", "01000000004", None, None),
    ("customer", "Mariam Tarek", "mariam@darlink.example", "01000000005", None, None),
    ("owner", "Dina Raouf", "dina@darlink.example", "01000000006", None, None),
]
FACILITIES = ["Air conditioning", "Balcony", "Elevator", "Furnished", "Garden", "Parking", "Pool", "Security"]

# publisher, title, type, purpose, city, district, street, m2, rooms, baths, price, review, availability, pictures, facilities, text
LISTINGS = [
    (3, "Nile view apartment in Zamalek", "apartment", "rent", "Cairo", "Zamalek", "14 Abu El Feda Street", 165, 3, 2, 42000, "approved", "available",
     ["nile", "live1", "bed1", "bed3"], ["Air conditioning", "Balcony", "Elevator", "Furnished", "Security"],
     "A bright seventh-floor apartment facing the Nile, with a wide balcony off the living room.\nThe building has two elevators and a guard at the door day and night. Shops and cafes are a short walk away."),
    (2, "Family villa with a private pool", "villa", "sale", "Giza", "Sheikh Zayed", "Beverly Hills, Villa 22", 420, 5, 4, 18500000, "approved", "available",
     ["villa1", "live2", "bed2"], ["Air conditioning", "Garden", "Parking", "Pool", "Security"],
     "A detached two-storey villa on a quiet corner plot. The ground floor opens onto the garden and the pool.\nThree bedrooms upstairs, two more on the ground floor, and covered parking for two cars."),
    (2, "Two-bedroom apartment near the AUC", "apartment", "sale", "Cairo", "New Cairo", "South 90th Street, Building 31", 130, 2, 2, 5200000, "approved", "available",
     ["apt1", "live3", "bed3"], ["Balcony", "Elevator", "Parking"],
     "Third floor of a six-storey building, five minutes by car from the university gate.\nDelivered fully finished in 2023 and never lived in."),
    (3, "Furnished studio in Maadi", "studio", "rent", "Cairo", "Maadi", "Road 9, Building 5", 55, 1, 1, 14500, "approved", "available",
     ["studio", "bed1"], ["Air conditioning", "Furnished", "Elevator"],
     "A compact studio on the first floor, above the shops of Road 9 and next to the metro station.\nRent includes the furniture and a washing machine."),
    (3, "Open-plan office on the Ring Road", "office", "rent", "Cairo", "New Cairo", "Tower 4, Fifth Settlement", 240, 6, 2, 95000, "approved", "available",
     ["office", "desk"], ["Air conditioning", "Elevator", "Parking", "Security"],
     "Half a floor on level six with windows on two sides. Space for about 30 desks plus two closed meeting rooms.\nFour parking places are included."),
    (6, "Duplex with a garden in October", "duplex", "sale", "Giza", "6th of October", "District 7, Block 12", 260, 4, 3, 7900000, "approved", "reserved",
     ["duplex", "live2", "bed2"], ["Garden", "Parking", "Security"],
     "Ground and first floor with a private entrance and an 80 square metre garden.\nClose to two international schools and the main bus line."),
    (6, "Corner shop on a busy street", "shop", "rent", "Alexandria", "Smouha", "Victor Emmanuel Street", 90, 1, 1, 38000, "approved", "available",
     ["shop"], ["Air conditioning", "Security"],
     "A corner shop with a twelve-metre glass front and a storage floor above.\nPreviously a bakery, so water, gas and extraction are already in place."),
    (3, "Classic apartment by Raml Station", "apartment", "sale", "Alexandria", "Raml Station", "8 Saad Zaghloul Street", 190, 4, 2, 6400000, "approved", "available",
     ["apt3", "live1", "bed2"], ["Balcony", "Elevator"],
     "High ceilings, original wooden floors and arched windows in a 1930s building.\nThe sea is three minutes away on foot. Plumbing and wiring were renewed in 2021."),
    (2, "Desert-edge villa in New Giza", "villa", "rent", "Giza", "New Giza", "Carnell Park, Villa 8", 380, 4, 4, 120000, "approved", "rented",
     ["villa2", "live3", "bed1"], ["Air conditioning", "Garden", "Furnished", "Parking", "Pool", "Security"],
     "A furnished villa at the edge of the compound with an open view to the west.\nAvailable for leases of one year or longer."),
    (6, "Garden-view apartment in Heliopolis", "apartment", "sale", "Cairo", "Heliopolis", "Korba, Baghdad Street", 175, 3, 2, 8100000, "approved", "sold",
     ["apt2", "live2", "bed3"], ["Balcony", "Elevator"],
     "A renovated apartment in Korba facing a small public garden.\nWalking distance to the metro and to Baron Palace."),
    (2, "Apartment for young families in Obour", "apartment", "rent", "Cairo", "Obour City", "First District, Building 9", 120, 3, 1, 9500, "pending", "available",
     ["apt1", "live1"], ["Balcony", "Parking"],
     "Second floor in a quiet residential block, opposite a kindergarten and a small park.\nThe kitchen is fitted. No commission."),
    (3, "Riverside penthouse, half price today only", "apartment", "sale", "Cairo", "Garden City", "Corniche El Nil", 300, 4, 3, 900000, "pending", "available",
     ["nile"], ["Balcony", "Elevator"],
     "Huge penthouse at a very special price. Call now and transfer the deposit before you visit."),
]


def seed(path, uploads):
    today = date.today()

    def day(offset, hour=11):
        return f"{today + timedelta(days=offset)} {hour:02d}:00"

    con = connect(path)
    password = generate_password_hash(DEMO_PASSWORD)
    with con:
        for i, (role, name, email, phone, agency, license_no) in enumerate(USERS, 1):
            con.execute("INSERT INTO users (user_id, role, full_name, email, phone, password_hash, created_at) VALUES (?,?,?,?,?,?,?)",
                        (i, role, name, email, phone, password, day(-60 + i * 5) + ":00"))
            if role == "agent":
                con.execute("INSERT INTO agent_profiles VALUES (?,?,?)", (i, agency, license_no))
        con.executemany("INSERT INTO facilities (name) VALUES (?)", [(f,) for f in FACILITIES])
        for i, (pub, title, kind, purpose, city, district, street, area, rooms, baths, price, review, avail, pics, facs, text) in enumerate(LISTINGS, 1):
            con.execute("INSERT OR IGNORE INTO locations (city, district) VALUES (?,?)", (city, district))
            loc = con.execute("SELECT location_id FROM locations WHERE city=? AND district=?", (city, district)).fetchone()[0]
            created = day(-1 if review == "pending" else -4 * i) + ":00"
            con.execute("""INSERT INTO properties (property_id, publisher_id, location_id, title, description, property_type, purpose, street_address,
                           area_sqm, rooms, bathrooms, price, moderation_status, availability, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (i, pub, loc, title, text, kind, purpose, street, area, rooms, baths, price, review, avail, created, created))
            for order, pic in enumerate(pics):
                name = f"seed_{i}_{order}.jpg"
                shutil.copy(PICTURES / f"{pic}.jpg", Path(uploads) / name)
                con.execute("INSERT INTO property_images (property_id, file_name, sort_order) VALUES (?,?,?)", (i, name, order))
            for fac in facs:
                con.execute("INSERT INTO property_facilities SELECT ?, facility_id FROM facilities WHERE name=?", (i, fac))
        con.executemany("INSERT INTO favorites VALUES (?,?,?)", [(4, 1, day(-3)), (4, 3, day(-2)), (4, 8, day(-1)), (5, 2, day(-1))])
        con.executemany("""INSERT INTO appointments (property_id, customer_id, scheduled_at, message, status, response_note, created_at)
                           VALUES (?,?,?,?,?,?,?)""", [
            (9, 4, day(-20, 12), "", "completed", None, day(-24)),
            (10, 5, day(-15, 10), "", "completed", None, day(-18)),
            (2, 5, day(-6, 13), "Interested in buying before summer.", "completed", None, day(-9)),
            (1, 4, day(3, 11), "I would like to see the balcony and the parking area.", "pending", None, day(-1)),
            (3, 4, day(5, 14), "Coming with my brother.", "approved", "Ask for me at the gate.", day(-2)),
            (3, 5, day(5, 14), "Is the price negotiable?", "pending", None, day(-1)),
            (8, 5, day(-3, 15), "", "rejected", "I am travelling that week, please choose another day.", day(-8))])
        con.executemany("""INSERT INTO transactions (property_id, customer_id, transaction_type, amount, lease_start, lease_end, recorded_at)
                           VALUES (?,?,?,?,?,?,?)""", [
            (10, 5, "sale", 7950000, None, None, day(-12) + ":00"),
            (9, 4, "rental", 115000, str(today - timedelta(days=10)), str(today + timedelta(days=355)), day(-10) + ":00")])
        con.executemany("INSERT INTO reports (property_id, reporter_id, reason, details, created_at) VALUES (?,?,?,?,?)", [
            (7, 5, "wrong_info", "The listing says 90 m² but the shop is closer to 60 m². I visited it last week.", day(-1) + ":30")])
        con.executemany("INSERT INTO notifications (user_id, message, link, is_read, created_at) VALUES (?,?,?,?,?)", [
            (4, f"Your visit to “Two-bedroom apartment near the AUC” on {day(5, 14)} was approved. Note: Ask for me at the gate.", "/visits", 0, day(-1) + ":00"),
            (3, f"Youssef Kamal asked to visit “Nile view apartment in Zamalek” on {day(3, 11)}.", "/publisher/requests", 0, day(-1) + ":00"),
            (2, f"Mariam Tarek asked to visit “Two-bedroom apartment near the AUC” on {day(5, 14)}.", "/publisher/requests", 0, day(-1) + ":00"),
            (1, "New report on “Corner shop on a busy street”.", "/admin/reports", 0, day(-1) + ":30")])
        con.executemany("INSERT INTO activity_logs (user_id, action, details, ip_address, created_at) VALUES (?,?,?,?,?)", [
            (6, "record_transaction", "#10 sale EGP 7,950,000", "127.0.0.1", day(-12) + ":00"),
            (2, "record_transaction", "#9 rental EGP 115,000", "127.0.0.1", day(-10) + ":00"),
            (2, "publish_listing", "#11 Apartment for young families in Obour", "127.0.0.1", day(-1, 9) + ":10"),
            (3, "publish_listing", "#12 Riverside penthouse, half price today only", "127.0.0.1", day(-1, 10) + ":25"),
            (4, "request_visit", f"#1 on {day(3, 11)}", "127.0.0.1", day(-1) + ":00"),
            (5, "report_listing", "#7: wrong_info", "127.0.0.1", day(-1) + ":30")])
    con.close()
