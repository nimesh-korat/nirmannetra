"""Integration: 3-photo set upload → AI → officer review (approve / re-take with compulsory instruction) → next step."""
import io
import math
from datetime import timedelta

import cv2
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import AuditLog, Notification, Photo, Profile, Scheme, Submission, Taluka, Village, Work
from core.sequence import STEPS, target_point
from verification import ml, synth


def last_noon():
    """Most recent 12:00 local time in the past — tests must not depend on whether they run by day or night."""
    loc = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
    return loc if loc < timezone.now() else loc - timedelta(days=1)


def offset(lat, lng, dx, dy):
    return lat + dy / 111320.0, lng + dx / (111320.0 * math.cos(math.radians(lat)))


class SetFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ml.load_stage_model(); ml.load_risk_model()
        t = Taluka.objects.create(name="Gadhada")
        cls.talati = User.objects.create_user("t", password="x", first_name="Nisha"); Profile.objects.create(user=cls.talati, role="TALATI", taluka=t)
        cls.tdo = User.objects.create_user("o", password="x", first_name="Vikram"); Profile.objects.create(user=cls.tdo, role="TDO", taluka=t, phone="9825000003")
        cls.ddo = User.objects.create_user("d", password="x"); Profile.objects.create(user=cls.ddo, role="DDO")
        v = Village.objects.create(taluka=t, name="Ugamedi")
        sc = Scheme.objects.create(code="MGNREGA", name="M")
        cls.pond = Work.objects.create(work_id="P-1", title="Farm pond", scheme=sc, village=v, work_type="Farm pond",
                                       sanctioned_lat=21.97, sanctioned_lng=71.58, geofence_m=60, assigned_to=cls.talati)
        s_lat, s_lng = 21.97, 71.60
        e_lat, e_lng = offset(s_lat, s_lng, 0, 1000)  # 1 km road going north
        cls.road = Work.objects.create(work_id="R-1", title="Road", scheme=sc, village=v, work_type="Road", sanctioned_lat=s_lat,
                                       sanctioned_lng=s_lng, end_lat=e_lat, end_lng=e_lng, geofence_m=80, assigned_to=cls.talati)

    def client_for(self, u):
        c = APIClient(); c.force_authenticate(u); return c

    def upload(self, work, sides=(1, 2, 3), stage=None, at=None, uuid=None, bad=None, seq=None, seed=0, captured=None):
        work.refresh_from_db()
        seq = work.current_seq if seq is None else seq
        st, pos = STEPS[seq]
        tlat, tlng, kind = target_point(work, pos)
        if at is not None:
            tlat, tlng = at
        data = {"work_id": work.work_id, "seq": seq, "client_uuid": uuid or f"{work.work_id}-{seq}-{seed}-{sides}"}
        for k in sides:
            img = synth.draw_scene(stage or st, seed=1000 * seq + 10 * k + seed)
            if bad and k in bad:
                img = bad[k](img)
            f = io.BytesIO(cv2.imencode(".jpg", img)[1].tobytes()); f.name = f"{k}.jpg"
            lat, lng = offset(tlat, tlng, 12 * math.cos(k * 2), 12 * math.sin(k * 2))
            data.update({f"image_{k}": f, f"lat_{k}": lat, f"lng_{k}": lng, f"accuracy_{k}": 6,
                         f"captured_at_{k}": (captured or last_noon()).isoformat()})
        return self.client_for(self.talati).post("/api/submissions/", data, format="multipart")

    def review(self, sub_id, action, sides=(), instruction="", user=None):
        return self.client_for(user or self.tdo).post(f"/api/submissions/{sub_id}/review/",
                                                      {"action": action, "sides": list(sides), "instruction": instruction}, format="json")

    # ------------------------------------------------------------------
    def test_full_set_approve_unlocks_next_step(self):
        r = self.upload(self.pond)
        self.assertEqual(r.status_code, 201, r.data)
        self.assertFalse(r.data["ai_flagged"], r.data)
        self.assertEqual(len(r.data["photos"]), 3)
        self.assertTrue(Notification.objects.filter(user=self.tdo, kind="submitted").exists())
        # second upload while waiting → refused
        self.assertEqual(self.upload(self.pond, uuid="again").status_code, 409)
        self.assertEqual(self.review(r.data["id"], "approve").status_code, 200)
        self.pond.refresh_from_db()
        self.assertEqual(self.pond.current_seq, 1)
        self.assertTrue(Notification.objects.filter(user=self.talati, kind="approved").exists())
        works = self.client_for(self.talati).get("/api/works/").data["works"]
        self.assertEqual(next(w for w in works if w["work_id"] == "P-1")["step"]["position"], "middle")

    def test_idempotent_offline_retry(self):
        a = self.upload(self.pond, uuid="same")
        b = self.upload(self.pond, uuid="same")
        self.assertEqual(a.status_code, 201); self.assertEqual(b.status_code, 200)
        self.assertEqual(Submission.objects.count(), 1)

    def test_all_three_photos_required(self):
        r = self.upload(self.pond, sides=(1, 2))
        self.assertEqual(r.status_code, 400)

    def test_cannot_skip_steps(self):
        r = self.upload(self.pond, seq=3)
        self.assertEqual(r.status_code, 409)

    def test_recapture_needs_instruction_and_only_flagged_sides(self):
        r = self.upload(self.pond, bad={2: synth.make_blurry})
        self.assertTrue(r.data["ai_flagged"])
        sid = r.data["id"]
        self.assertEqual(self.review(sid, "recapture", [2], "").status_code, 400)       # no instruction → refused
        self.assertEqual(self.review(sid, "recapture", [], "Retake it").status_code, 400)  # nothing ticked → refused
        self.assertEqual(self.review(sid, "recapture", [2], "Side 2 is blurry, retake in daylight").status_code, 200)
        n = Notification.objects.get(user=self.talati, kind="recapture")
        self.assertIn("blurry", n.body)
        state = next(w for w in self.client_for(self.talati).get("/api/works/").data["works"] if w["work_id"] == "P-1")["step"]
        self.assertEqual((state["state"], state["sides"]), ("recapture", [2]))
        self.assertEqual(self.upload(self.pond, sides=(1,), uuid="wrong").status_code, 400)  # must re-take side 2
        r2 = self.upload(self.pond, sides=(2,), uuid="fix", seed=7)
        self.assertEqual(r2.status_code, 201, r2.data)
        self.assertEqual(r2.data["round"], 2)
        self.assertEqual(Photo.objects.filter(submission_id=sid, superseded=True).count(), 1)
        self.assertEqual(len(r2.data["photos"]), 3)  # sides 1 & 3 kept, new side 2
        self.assertEqual(self.review(sid, "approve").status_code, 200)

    def test_road_distance_is_to_the_step_point(self):
        """Start photos must be at the START of the road, not just anywhere on it."""
        st_lat, st_lng = self.road.sanctioned_lat, self.road.sanctioned_lng
        end = (self.road.end_lat, self.road.end_lng)
        r = self.upload(self.road, at=end, uuid="wrong-end")  # step 1 = Start, but taken at the END point
        self.assertTrue(r.data["ai_flagged"])
        p = Photo.objects.filter(submission_id=r.data["id"]).first()
        self.assertFalse(p.verification.location_ok)
        self.assertAlmostEqual(p.verification.distance_m, 1000, delta=25)  # ~1 km, correctly measured
        self.assertIn("START point", p.verification.location_detail)

    def test_night_photo_is_flagged(self):
        night = timezone.localtime(last_noon()).replace(hour=21, minute=30) - timedelta(days=1)
        r = self.upload(self.pond, captured=night, uuid="night")
        self.assertTrue(r.data["ai_flagged"])
        p = Photo.objects.filter(submission_id=r.data["id"]).first()
        self.assertFalse(p.verification.time_ok)
        self.assertIn("night", p.verification.time_detail)
        self.assertIn("રાત્રે", p.verification.reasons_gu[0])

    def test_laptop_screen_photo_is_flagged(self):
        import random
        from core.management.commands.train_quality_models import photo_of_screen
        r = self.upload(self.pond, bad={2: lambda img: photo_of_screen(img, random.Random(4), frame=True)}, uuid="laptop")
        p = Photo.objects.get(submission_id=r.data["id"], side=2)
        self.assertTrue(p.verification.location_ok)
        self.assertFalse(p.verification.quality_ok)
        self.assertIn("screen", p.verification.quality_detail)

    def test_blurry_and_dark_photos_are_flagged(self):
        r = self.upload(self.pond, bad={1: lambda img: cv2.GaussianBlur(img, (0, 0), 4), 3: synth.make_dark}, uuid="q")
        p1 = Photo.objects.get(submission_id=r.data["id"], side=1)
        p3 = Photo.objects.get(submission_id=r.data["id"], side=3)
        self.assertIn("blurry", p1.verification.quality_detail)
        self.assertIn("too dark", p3.verification.quality_detail)
        self.assertNotIn("screen", p3.verification.quality_detail)   # a dark photo is only "too dark"
        self.assertTrue(Photo.objects.get(submission_id=r.data["id"], side=2).verification.quality_ok)

    def test_sun_position(self):
        import datetime as d
        from zoneinfo import ZoneInfo
        from verification.quality import sun_altitude
        ist = ZoneInfo("Asia/Kolkata")
        self.assertGreater(sun_altitude(22.17, 71.67, d.datetime(2026, 11, 26, 12, 30, tzinfo=ist)), 40)   # Botad noon
        self.assertLess(sun_altitude(22.17, 71.67, d.datetime(2026, 11, 26, 21, 0, tzinfo=ist)), -30)     # Botad 9 pm
        self.assertLess(abs(sun_altitude(22.17, 71.67, d.datetime(2026, 11, 26, 18, 0, tzinfo=ist))), 3)  # ~sunset

    def test_distance_maths(self):
        from verification.checks import haversine_m
        self.assertAlmostEqual(haversine_m(21.97, 71.58, 21.98, 71.58), 1111.9, delta=1)   # 0.01° latitude
        self.assertAlmostEqual(haversine_m(21.97, 71.58, 21.97, 71.59), 1031.5, delta=2)   # 0.01° longitude at 21.97°N

    def test_completing_last_step_closes_site(self):
        self.pond.current_seq = len(STEPS) - 1; self.pond.save()
        r = self.upload(self.pond)
        self.review(r.data["id"], "approve")
        self.pond.refresh_from_db()
        self.assertEqual(self.pond.status, "closed")
        self.assertTrue(Notification.objects.filter(user=self.ddo, kind="closed").exists())

    def test_right_location_wrong_image_is_flagged(self):
        from sklearn.datasets import load_sample_image
        flower = cv2.cvtColor(load_sample_image("flower.jpg"), cv2.COLOR_RGB2BGR)
        r = self.upload(self.pond, bad={1: lambda img: flower})
        p = Photo.objects.get(submission_id=r.data["id"], side=1)
        self.assertTrue(p.verification.location_ok)
        self.assertFalse(p.verification.scene_ok)
        self.assertTrue(r.data["ai_flagged"])

    def test_history_and_pages(self):
        r = self.upload(self.pond)
        h = self.client_for(self.talati).get("/api/history/").data
        self.assertEqual(len(h), 3); self.assertTrue(h[0]["thumb"].endswith(".jpg")); self.assertTrue(h[0]["step"])
        self.client.force_login(User.objects.create_superuser("admin", "a@b.c", "x"))
        for url in ["/dashboard/", "/review/", f"/review/{r.data['id']}/", "/works/", "/works/P-1/", "/works/P-1/edit/", "/works/new/",
                    "/map/", "/map/data.json", "/notifications/", "/profile/", "/audit/", "/reports/", "/reports/works.csv",
                    "/reports/kpi.csv", "/users/"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_review_from_dashboard_form(self):
        r = self.upload(self.pond)
        self.client.force_login(self.tdo)
        resp = self.client.post(f"/review/{r.data['id']}/", {"action": "recapture", "sides": ["3"], "instruction": ""})
        self.assertEqual(Submission.objects.get(pk=r.data["id"]).status, "pending")  # refused: instruction compulsory
        self.client.post(f"/review/{r.data['id']}/", {"action": "recapture", "sides": ["3"], "instruction": "Show the inlet side"})
        self.assertEqual(Submission.objects.get(pk=r.data["id"]).status, "recapture")
        self.assertTrue(AuditLog.objects.filter(event="set_recapture").exists())


class LoginTests(TestCase):
    def test_back_to_login_while_signed_in_redirects(self):
        u = User.objects.create_user("o", password="pw123456"); Profile.objects.create(user=u, role="DDO")
        self.client.force_login(u)
        r = self.client.get("/accounts/login/")
        self.assertEqual(r.status_code, 302)                       # no login form while signed in
        r = self.client.get("/dashboard/")
        self.assertIn("no-store", r["Cache-Control"])              # Back after sign-out can't show a cached page

    def test_logout(self):
        u = User.objects.create_user("t", password="x"); Profile.objects.create(user=u, role="TALATI")
        self.client.force_login(u)
        self.assertContains(self.client.get("/field/"), 'id="logoutForm"')
        self.client.post("/accounts/logout/", {"next": "/accounts/login/?next=/field/"})
        self.assertIn("/accounts/login/", self.client.get("/field/").url)


class KMeansTests(TestCase):
    def test_one_corner_pattern(self):
        pts = [(i * 3.0, i * 2.0) for i in range(6)]
        ok, msg, _ = ml.gps_pattern(pts, 1200, 60, end_xy=(0, 1200))
        self.assertFalse(ok); self.assertIn("cover only", msg)
        spread = [(0, t) for t in (10, 300, 620, 900, 1180)]
        self.assertTrue(ml.gps_pattern(spread, 1200, 60, end_xy=(0, 1200))[0])
