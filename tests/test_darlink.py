"""Automated tests, named after the requirements they check.  Run:  python -m unittest -v"""
import io
import re
import shutil
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from darlink import create_app, database  # noqa: E402
from darlink.seed import DEMO_PASSWORD, seed  # noqa: E402

JPG = b"\xff\xd8\xff\xe0" + b"0" * 200


class Base(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.app = create_app(self.folder, testing=True)
        seed(self.app.config["DATABASE"], self.app.config["UPLOADS"])
        self.client = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.folder)

    def sql(self, query, *args):
        con = database.connect(self.app.config["DATABASE"])
        rows = con.execute(query, args).fetchall()
        con.commit()
        con.close()
        return rows

    def post(self, url, follow=True, client=None, **data):
        client = client or self.client
        page = client.get("/login").data if client.get("/login").status_code == 200 else client.get("/").data
        data["csrf_token"] = re.search(rb'name="csrf_token" value="(\w+)"', page).group(1).decode()
        response = client.post(url, data=data, follow_redirects=follow, content_type="multipart/form-data")
        response.body = response.get_data(as_text=True)
        return response

    def login(self, who, password=DEMO_PASSWORD, client=None):
        return self.post("/login", client=client, email=f"{who}@darlink.example", password=password)

    def new_listing(self, **changes):
        data = dict(title="Sunny apartment for testing", description="A long enough description for the test listing.", property_type="apartment",
                    purpose="rent", city="Cairo", district="Dokki", street_address="1 Test Street", area_sqm="100", rooms="2", bathrooms="1",
                    price="12,000", facility=["Balcony"], images=[(io.BytesIO(JPG), "a.jpg")])
        data.update(changes)
        return self.post("/publisher/listings/new", **data)


class Accounts(Base):
    FORM = dict(role="customer", full_name="Test Person", email="new@test.example", phone="01012345678", password="Secret123", confirm="Secret123")

    def test_register_logs_in_and_hashes_password(self):
        self.assertIn("Welcome to DarLink", self.post("/register", **self.FORM).body)
        stored = self.sql("SELECT password_hash FROM users WHERE email='new@test.example'")[0][0]
        self.assertNotIn("Secret123", stored)

    def test_register_shows_every_error(self):
        r = self.post("/register", **{**self.FORM, "email": "bad", "phone": "12", "password": "short", "confirm": "x"})
        self.assertEqual(r.status_code, 422)
        for text in ("valid email", "10 to 15 digits", "at least 8 characters", "do not match"):
            self.assertIn(text, r.body)

    def test_register_rejects_duplicate_email_and_admin_role(self):
        self.assertIn("already has an account", self.post("/register", **{**self.FORM, "email": "OWNER@darlink.example"}).body)
        self.assertIn("Choose an account type", self.post("/register", **{**self.FORM, "role": "admin"}).body)

    def test_agent_needs_license(self):
        self.assertIn("License number must be", self.post("/register", **{**self.FORM, "role": "agent"}).body)

    def test_account_locks_after_five_failures(self):
        for _ in range(4):
            self.assertIn("incorrect", self.login("owner", "wrong").body)
        self.assertIn("Too many failed attempts", self.login("owner", "wrong").body)
        self.assertIn("Too many failed attempts", self.login("owner").body)  # correct password, still locked

    def test_logout_and_protected_pages(self):
        self.login("customer")
        self.post("/logout")
        self.assertIn("/login", self.client.get("/favorites").headers["Location"])

    def test_change_password(self):
        self.login("customer")
        self.assertIn("current password is incorrect", self.post("/profile", form="password", current="no", password="Newpass12", confirm="Newpass12").body)
        self.assertIn("Password changed", self.post("/profile", form="password", current=DEMO_PASSWORD, password="Newpass12", confirm="Newpass12").body)

    def test_login_never_redirects_to_other_sites(self):
        r = self.post("/login?next=//evil.example", follow=False, email="customer@darlink.example", password=DEMO_PASSWORD)
        self.assertEqual(r.headers["Location"], "/")


class Listings(Base):
    def test_publish_review_and_go_live(self):
        self.login("owner")
        self.assertIn("Listing submitted", self.new_listing().body)
        pid = self.sql("SELECT MAX(property_id) FROM properties")[0][0]
        visitor = self.app.test_client()
        self.assertEqual(visitor.get(f"/property/{pid}").status_code, 404)  # hidden until approved
        self.post("/logout")
        self.login("admin")
        self.assertIn("Listing approved", self.post(f"/admin/listings/{pid}", decision="approved").body)
        self.assertEqual(visitor.get(f"/property/{pid}").status_code, 200)

    def test_publish_validation(self):
        self.login("owner")
        r = self.new_listing(price="-5", title="x", images=[(io.BytesIO(b"<script>"), "a.jpg")])
        for text in ("Price must be", "Title must be", "Only JPG, PNG and WebP"):
            self.assertIn(text, r.body)
        self.assertIn("Add 1 to 8 images", self.new_listing(images=[]).body)

    def test_edit_returns_to_review(self):
        self.login("owner")
        self.assertEqual(self.client.get("/publisher/listings/3/edit").status_code, 200)
        r = self.post("/publisher/listings/3/edit", title="Edited apartment title", description="A long enough description for the test listing.",
                      property_type="apartment", purpose="sale", city="Cairo", district="Dokki", street_address="1 Test Street", area_sqm="100",
                      rooms="2", bathrooms="1", price="5000000")
        self.assertIn("back in review", r.body)
        self.assertEqual(self.sql("SELECT moderation_status FROM properties WHERE property_id=3")[0][0], "pending")

    def test_cannot_touch_another_publishers_listing(self):
        self.login("owner")  # listing 1 belongs to the agent
        self.assertEqual(self.client.get("/publisher/listings/1/edit").status_code, 403)
        self.assertEqual(self.post("/publisher/listings/1/remove").status_code, 403)

    def test_availability_rules(self):
        self.login("owner")
        self.assertIn("Availability updated", self.post("/publisher/listings/2/availability", availability="reserved").body)
        self.assertIn("cannot change", self.post("/publisher/listings/2/availability", availability="sold").body)

    def test_remove_hides_and_cancels_visits(self):
        self.login("owner")
        self.post("/publisher/listings/3/remove")
        self.assertEqual(self.app.test_client().get("/property/3").status_code, 404)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM appointments WHERE property_id=3 AND status IN ('pending','approved')")[0][0], 0)


class Search(Base):
    def titles(self, query):
        return re.findall(r'<h3><a href="/property/\d+">(.*?)</a>', self.client.get("/search?" + query).get_data(as_text=True))

    def test_filters(self):
        self.assertEqual(self.titles("type=studio"), ["Furnished studio in Maadi"])
        self.assertEqual(self.titles("city=Alexandria&purpose=sale"), ["Classic apartment by Raml Station"])
        self.assertEqual(self.titles("min_price=90000&max_price=100000"), ["Open-plan office on the Ring Road"])
        self.assertEqual(set(self.titles("facility=Pool&facility=Garden")), {"Family villa with a private pool", "Desert-edge villa in New Giza"})
        self.assertEqual(self.titles("q=zamalek"), ["Nile view apartment in Zamalek"])

    def test_pending_listings_never_appear(self):
        self.assertEqual(self.titles("q=Obour"), [])

    def test_bad_and_empty_searches(self):
        self.assertIn("higher than the maximum", self.client.get("/search?min_price=9&max_price=1").get_data(as_text=True))
        self.assertIn("whole numbers", self.client.get("/search?min_price=abc").get_data(as_text=True))
        self.assertIn("No properties match", self.client.get("/search?q=nowhere").get_data(as_text=True))

    def test_sql_injection_is_plain_text(self):
        self.assertEqual(self.titles("q=' OR 1=1 --"), [])
        self.assertEqual(self.titles("q=%25"), [])  # a typed % is not a wildcard

    def test_search_speed_with_1000_listings(self):
        self.sql("""WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i < 1000)
                    INSERT INTO properties (publisher_id, location_id, title, description, property_type, purpose, street_address, area_sqm, rooms,
                    bathrooms, price, moderation_status, created_at, updated_at)
                    SELECT 2, 1, 'Load test '||i, 'x', 'apartment', 'rent', 'x', 100, 2, 1, 1000+i, 'approved', '2026-01-01', '2026-01-01' FROM n""")
        self.sql("INSERT INTO property_images (property_id, file_name) SELECT property_id, 'load'||property_id||'.jpg' FROM properties WHERE title LIKE 'Load%'")
        start = time.perf_counter()
        self.assertEqual(self.client.get("/search?q=Load&sort=price_high").status_code, 200)
        self.assertLess(time.perf_counter() - start, 2)


class Customers(Base):
    def day(self, offset):
        return str(date.today() + timedelta(days=offset))

    def test_favorites(self):
        self.login("customer")
        self.assertIn("Saved to your favorites", self.post("/property/2/favorite").body)
        self.assertIn("Family villa", self.client.get("/favorites").get_data(as_text=True))
        self.assertIn("Removed from your favorites", self.post("/property/2/favorite").body)

    def test_visit_request_approve_cancel(self):
        self.login("customer")
        self.assertIn("Visit requested", self.post("/property/2/visit", date=self.day(4), time="10:00", message="Hi").body)
        self.assertIn("already have an open visit", self.post("/property/2/visit", date=self.day(6), time="10:00").body)
        vid = self.sql("SELECT MAX(appointment_id) FROM appointments")[0][0]
        self.post("/logout")
        self.login("owner")
        self.assertIn("Visit approved", self.post(f"/publisher/requests/{vid}", decision="approved", note="See you").body)
        self.post("/logout")
        self.login("customer")
        self.assertIn("was approved. Note: See you", self.client.get("/notifications").get_data(as_text=True))
        self.assertIn("Visit cancelled", self.post(f"/visits/{vid}/cancel").body)

    def test_visit_time_rules(self):
        self.login("customer")
        for form, text in (({"date": self.day(-1), "time": "10:00"}, "at least 2 hours"), ({"date": self.day(90), "time": "10:00"}, "next 60 days"),
                           ({"date": self.day(3), "time": "03:00"}, "between 09:00 and 17:00"), ({"date": "", "time": "10:00"}, "Choose a date")):
            self.assertIn(text, self.post("/property/2/visit", **form).body)
        self.assertIn("visits right now", self.post("/property/6/visit", date=self.day(3), time="10:00").body)  # reserved

    def test_two_visits_cannot_share_a_slot(self):
        self.login("owner")  # sample data: visit 5 is approved and visit 6 asks for the same slot
        self.assertIn("already approved another visit", self.post("/publisher/requests/6", decision="approved").body)
        self.post("/logout")
        self.login("customer")
        self.post("/visits/5/cancel")
        self.assertIn("Visit requested", self.post("/property/3/visit", date=self.day(5), time="14:00").body)

    def test_cannot_cancel_someone_elses_visit(self):
        self.login("mariam")
        self.assertEqual(self.post("/visits/4/cancel").status_code, 403)

    def test_report_listing_once(self):
        self.login("customer")
        self.assertIn("Report sent", self.post("/property/1/report", reason="fake", details="This looks fake to me.").body)
        self.assertIn("already reported", self.post("/property/1/report", reason="fake", details="This looks fake to me.").body)


class Deals(Base):
    def test_sale_closes_the_listing(self):
        self.login("owner")
        self.assertIn("customer who visited", self.post("/publisher/listings/2/deal", customer_id="4", amount="18000000").body)
        self.assertIn("Deal recorded", self.post("/publisher/listings/2/deal", customer_id="5", amount="18,000,000").body)
        self.assertEqual(self.sql("SELECT availability FROM properties WHERE property_id=2")[0][0], "sold")
        self.assertIn("Only an approved listing", self.post("/publisher/listings/2/deal", customer_id="5", amount="1").body)

    def test_rental_needs_valid_lease(self):
        self.sql("INSERT INTO appointments (property_id, customer_id, scheduled_at, status, created_at) VALUES (4,5,'2026-01-01 10:00','completed','x')")
        self.login("agent")
        self.assertIn("must end after", self.post("/publisher/listings/4/deal", customer_id="5", amount="14000", lease_start="2027-05-01", lease_end="2027-04-01").body)
        self.assertIn("Deal recorded", self.post("/publisher/listings/4/deal", customer_id="5", amount="14000", lease_start="2027-05-01", lease_end="2028-04-30").body)


class Administration(Base):
    def test_only_admin_reaches_admin_pages(self):
        for who in ("customer", "owner"):
            client = self.app.test_client()
            self.login(who, client=client)
            for page in ("", "/users", "/listings", "/reports", "/transactions", "/activity"):
                self.assertEqual(client.get("/admin" + page).status_code, 403)

    def test_suspension_ends_session_and_hides_listings(self):
        agent = self.app.test_client()
        self.login("agent", client=agent)
        self.login("admin")
        self.assertIn("Account suspended", self.post("/admin/users/3/status", status="suspended").body)
        self.assertEqual(agent.get("/publisher").status_code, 302)
        self.assertIn("suspended", self.login("agent", client=agent).body)
        self.assertEqual(self.app.test_client().get("/property/1").status_code, 404)
        self.assertIn("Account reactivated", self.post("/admin/users/3/status", status="active").body)
        self.assertIn("cannot be suspended", self.post("/admin/users/1/status", status="suspended").body)

    def test_rejection_needs_reason(self):
        self.login("admin")
        self.assertIn("Give the publisher a reason", self.post("/admin/listings/12", decision="rejected").body)
        self.assertIn("Listing rejected", self.post("/admin/listings/12", decision="rejected", note="Asks for a deposit before a visit.").body)

    def test_report_removes_listing(self):
        self.login("admin")
        self.assertIn("report resolved", self.post("/admin/reports/1", decision="remove").body)
        self.assertEqual(self.app.test_client().get("/property/7").status_code, 404)
        self.assertIn("already handled", self.post("/admin/reports/1", decision="dismiss").body)

    def test_monitoring_pages(self):
        self.login("admin")
        for page, text in (("", "Listings to review"), ("/transactions", "7,950,000"), ("/activity", "Record transaction"), ("/users?q=mariam", "mariam@")):
            self.assertIn(text, self.client.get("/admin" + page).get_data(as_text=True))


class ReceiptsAndVisitControl(Base):
    def test_receipt_is_only_for_the_people_in_the_deal(self):  # FR-61, FR-62
        deal = self.sql("SELECT t.transaction_id, t.amount, c.email AS buyer, o.email AS seller FROM transactions t JOIN properties p USING (property_id) "
                        "JOIN users c ON c.user_id = t.customer_id JOIN users o ON o.user_id = p.publisher_id LIMIT 1")[0]
        url = f"/receipt/{deal['transaction_id']}"
        self.assertEqual(self.client.get(url).status_code, 302)
        allowed = {deal["buyer"], deal["seller"], "admin@darlink.example"}
        for row in self.sql("SELECT email FROM users WHERE status='active'"):
            client = self.app.test_client()
            self.login(row["email"].split("@")[0], client=client)
            page = client.get(url)
            self.assertEqual(page.status_code, 200 if row["email"] in allowed else 403, row["email"])
            if page.status_code == 200:
                self.assertIn(f"{deal['amount']:,}", page.get_data(as_text=True))
        self.assertEqual(client.get("/receipt/9999").status_code, 404)

    def test_admin_cancels_visit_with_reason_and_both_are_told(self):  # FR-63, FR-64
        self.login("admin")
        visit = self.sql("SELECT a.*, p.publisher_id FROM appointments a JOIN properties p USING (property_id) WHERE a.status IN ('pending','approved')")[0]
        url = f"/admin/visits/{visit['appointment_id']}/cancel"
        self.assertIn("Write a reason", self.post(url).body)
        self.assertIn("Visit cancelled", self.post(url, reason="The building is closed.").body)
        for person in (visit["customer_id"], visit["publisher_id"]):
            self.assertTrue(self.sql("SELECT 1 FROM notifications WHERE user_id=? AND message LIKE '%The building is closed.%'", person))
        self.assertIn("no longer be cancelled", self.post(url, reason="Again").body)

    def test_only_admin_can_use_visit_control(self):
        self.login("customer")
        self.assertEqual(self.client.get("/admin/visits").status_code, 403)
        self.assertEqual(self.post("/admin/visits/1/cancel", reason="x").status_code, 403)


class Security(Base):
    def test_too_many_requests_are_refused(self):  # NFR-19
        codes = [self.client.get("/login").status_code for _ in range(self.app.config["RATE_LIMIT"] + 1)]
        self.assertEqual((codes[-2], codes[-1]), (200, 429))
        self.assertEqual(self.client.get("/static/style.css").status_code, 200)

    def test_forms_need_a_csrf_token(self):
        self.assertEqual(self.client.post("/login", data={"email": "a", "password": "b"}).status_code, 400)

    def test_scripts_are_escaped(self):
        self.login("owner")
        self.new_listing(title="<script>alert(1)</script>")
        self.assertNotIn("<script>alert", self.client.get("/publisher").get_data(as_text=True))

    def test_headers_and_cookie(self):
        r = self.client.get("/login")
        self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
        self.assertIn("HttpOnly", r.headers["Set-Cookie"])

    def test_upload_path_cannot_escape(self):
        self.assertEqual(self.client.get("/media/..%2fsecret.key").status_code, 404)


if __name__ == "__main__":
    unittest.main()
