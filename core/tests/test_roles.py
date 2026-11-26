"""Who can see / add / assign / manage what.

DDO: everything, manages TDO + Talati + Audit users, adds sites anywhere.
TDO: own taluka only, manages own Talatis, adds sites in own taluka and assigns them to own Talatis. No field app.
Talati: field app only, sees only sites assigned to them.
"""
import io

import cv2
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import Profile, Scheme, Taluka, Village, Work
from verification import synth


def mkuser(name, role, taluka=None):
    u = User.objects.create_user(name, password="pw123456", first_name=name)
    Profile.objects.create(user=u, role=role, taluka=taluka)
    return u


class RoleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.g, cls.b = Taluka.objects.create(name="Gadhada"), Taluka.objects.create(name="Botad")
        cls.vg, cls.vb = Village.objects.create(taluka=cls.g, name="Ugamedi"), Village.objects.create(taluka=cls.b, name="Paliyad")
        cls.ddo, cls.audit = mkuser("ddo", "DDO"), mkuser("aud", "AUDIT")
        cls.tdo_g, cls.tdo_b = mkuser("tdo_g", "TDO", cls.g), mkuser("tdo_b", "TDO", cls.b)
        cls.tal_g1, cls.tal_g2, cls.tal_b = mkuser("tal_g1", "TALATI", cls.g), mkuser("tal_g2", "TALATI", cls.g), mkuser("tal_b", "TALATI", cls.b)
        sc = Scheme.objects.create(code="MGNREGA", name="M")
        mk = lambda wid, v, a: Work.objects.create(work_id=wid, title=wid, scheme=sc, village=v, work_type="Farm pond",
                                                   sanctioned_lat=21.97, sanctioned_lng=71.58, assigned_to=a)
        cls.w_g1, cls.w_g2, cls.w_b, cls.w_new = mk("G-1", cls.vg, cls.tal_g1), mk("G-2", cls.vg, cls.tal_g2), mk("B-1", cls.vb, cls.tal_b), mk("G-NEW", cls.vg, None)

    def login(self, u):
        self.client.force_login(u)

    def api(self, u):
        c = APIClient(); c.force_authenticate(u); return c

    # ---------------- landing pages / field app
    def test_landing_pages(self):
        for u, dest in [(self.ddo, "/dashboard/"), (self.tdo_g, "/dashboard/"), (self.audit, "/dashboard/"), (self.tal_g1, "/field/")]:
            self.login(u)
            self.assertEqual(self.client.get("/").url, dest, u.username)

    def test_officers_have_no_field_app(self):
        for u in (self.ddo, self.tdo_g):
            self.login(u)
            self.assertEqual(self.client.get("/field/").url, "/dashboard/")
            self.assertNotContains(self.client.get("/dashboard/"), 'href="/field/"')
        self.login(self.tal_g1)
        self.assertEqual(self.client.get("/dashboard/").url, "/field/")  # Talati can't open the dashboard

    # ---------------- what each role sees
    def test_talati_sees_only_assigned_sites(self):
        ids = {w["work_id"] for w in self.api(self.tal_g1).get("/api/works/").data["works"]}
        self.assertEqual(ids, {"G-1"})
        self.assertEqual(self.api(mkuser("tal_none", "TALATI", self.g)).get("/api/works/").data["works"], [])  # nothing assigned → nothing

    def test_talati_cannot_upload_to_unassigned_site(self):
        data = {"work_id": "G-2", "seq": 0}
        for k in (1, 2, 3):
            f = io.BytesIO(cv2.imencode(".jpg", synth.draw_scene("excavation", k))[1].tobytes()); f.name = "x.jpg"
            data.update({f"image_{k}": f, f"lat_{k}": 21.97, f"lng_{k}": 71.58})
        r = self.api(self.tal_g1).post("/api/submissions/", data, format="multipart")
        self.assertEqual(r.status_code, 403)

    def test_talati_sees_tdo_contact(self):
        Profile.objects.filter(user=self.tdo_g).update(phone="9825000003")
        c = self.api(self.tal_g1).get("/api/works/").data["contacts"]
        self.assertEqual(c[0]["role"], "TDO"); self.assertEqual(c[0]["phone"], "9825000003")

    def test_tdo_sees_only_own_taluka(self):
        self.login(self.tdo_g)
        r = self.client.get("/works/")
        self.assertContains(r, "G-1"); self.assertContains(r, "G-NEW"); self.assertNotContains(r, "B-1")
        self.assertEqual(self.client.get("/works/B-1/").status_code, 302)
        csv = self.client.get("/reports/works.csv").content.decode()
        self.assertIn("G-1", csv); self.assertNotIn("B-1", csv)
        from core.models import Submission
        sub = Submission.objects.create(work=self.w_b, seq=0, stage="excavation", position="start")
        r = self.api(self.tdo_g).post(f"/api/submissions/{sub.pk}/review/", {"action": "approve"}, format="json")
        self.assertEqual(r.status_code, 400); self.assertEqual(Submission.objects.get(pk=sub.pk).status, "pending")

    def test_ddo_sees_everything(self):
        self.login(self.ddo)
        r = self.client.get("/works/")
        for wid in ("G-1", "G-2", "B-1", "G-NEW"):
            self.assertContains(r, wid)

    # ---------------- adding & assigning sites
    def site_form(self, wid, village, talati=""):
        return {"work_id": wid, "title": "Check dam", "scheme": "MGNREGA", "village": village.pk, "work_type": "Check dam",
                "lat": "21.98", "lng": "71.59", "geofence_m": "80", "assigned_to": talati.pk if talati else ""}

    def test_site_form_catches_swapped_coordinates(self):
        self.login(self.ddo)
        bad = self.site_form("G-SW", self.vg); bad.update(lat="71.59", lng="21.98")
        self.client.post("/works/new/", bad)
        self.assertFalse(Work.objects.filter(work_id="G-SW").exists())
        road = self.site_form("G-RD", self.vg); road.update(linear="on", end_lat="21.99", end_lng="71.59")
        self.client.post("/works/new/", road)
        self.assertIsNotNone(Work.objects.get(work_id="G-RD").end_lat)

    def test_assignment_notifies_talati_and_ddo_site_notifies_tdo(self):
        from core.models import Notification
        self.login(self.ddo)
        self.client.post("/works/new/", self.site_form("G-N", self.vg, self.tal_g2))
        self.assertTrue(Notification.objects.filter(user=self.tal_g2, kind="assigned").exists())
        self.assertTrue(Notification.objects.filter(user=self.tdo_g, kind="site_added").exists())

    def test_tdo_adds_and_assigns_sites_in_own_taluka_only(self):
        self.login(self.tdo_g)
        self.client.post("/works/new/", self.site_form("G-9", self.vg, self.tal_g2))
        self.assertEqual(Work.objects.get(work_id="G-9").assigned_to, self.tal_g2)
        self.client.post("/works/new/", self.site_form("B-9", self.vb))  # other taluka
        self.assertFalse(Work.objects.filter(work_id="B-9").exists())
        self.client.post("/works/new/", self.site_form("G-10", self.vg, self.tal_b))  # Talati of another taluka
        self.assertFalse(Work.objects.filter(work_id="G-10").exists())
        self.client.post("/works/G-NEW/assign/", {"assigned_to": self.tal_g1.pk})
        self.assertEqual(Work.objects.get(work_id="G-NEW").assigned_to, self.tal_g1)
        self.client.post("/works/B-1/assign/", {"assigned_to": ""})  # can't touch Botad
        self.assertEqual(Work.objects.get(work_id="B-1").assigned_to, self.tal_b)

    def test_ddo_adds_sites_anywhere(self):
        self.login(self.ddo)
        self.client.post("/works/new/", self.site_form("B-9", self.vb, self.tal_b))
        self.assertEqual(Work.objects.get(work_id="B-9").assigned_to, self.tal_b)

    def test_audit_and_talati_cannot_add_sites(self):
        for u in (self.audit, self.tal_g1):
            self.login(u)
            self.client.post("/works/new/", self.site_form("X-1", self.vg))
        self.assertFalse(Work.objects.filter(work_id="X-1").exists())

    # ---------------- user management
    def user_form(self, uname, role="", taluka=None):
        return {"username": uname, "password": "secret12", "first_name": uname, "role": role, "taluka": taluka.pk if taluka else ""}

    def test_ddo_manages_tdo_talati_audit(self):
        self.login(self.ddo)
        self.client.post("/users/new/", self.user_form("tdo_new", "TDO", self.b))
        self.client.post("/users/new/", self.user_form("tal_new", "TALATI", self.g))
        self.assertEqual(User.objects.get(username="tdo_new").profile.role, "TDO")
        self.assertEqual(User.objects.get(username="tal_new").profile.taluka, self.g)
        r = self.client.post(f"/users/{self.tdo_b.pk}/", {"action": "deactivate"})
        self.tdo_b.refresh_from_db(); self.assertFalse(self.tdo_b.is_active)
        self.client.post("/users/new/", self.user_form("ddo2", "DDO"))  # can't create another DDO
        self.assertFalse(User.objects.filter(username="ddo2").exists())

    def test_tdo_manages_only_own_talatis(self):
        self.login(self.tdo_g)
        self.client.post("/users/new/", self.user_form("tal_bad", "TDO", self.b))  # user in another taluka → refused
        self.assertFalse(User.objects.filter(username="tal_bad").exists())
        self.client.post("/users/new/", self.user_form("tal_x", "TDO", self.g))   # asks for TDO role → can only create a Talati
        u = User.objects.get(username="tal_x")
        self.assertEqual((u.profile.role, u.profile.taluka), ("TALATI", self.g))
        r = self.client.get("/users/")
        self.assertContains(r, "tal_g1"); self.assertNotContains(r, "tal_b"); self.assertNotContains(r, "tdo_b")
        self.client.post(f"/users/{self.tal_b.pk}/", {"action": "deactivate"})       # other taluka
        self.client.post(f"/users/{self.tdo_b.pk}/", {"action": "deactivate"})       # a TDO
        self.tal_b.refresh_from_db(); self.tdo_b.refresh_from_db()
        self.assertTrue(self.tal_b.is_active and self.tdo_b.is_active)
        self.client.post(f"/users/{self.tal_g1.pk}/", {"action": "password", "new_password": "newpass1"})
        self.tal_g1.refresh_from_db(); self.assertTrue(self.tal_g1.check_password("newpass1"))
        self.client.post(f"/users/{self.tal_g1.pk}/", {"action": "move_works", "to": self.tal_g2.pk})
        self.assertEqual(Work.objects.get(work_id="G-1").assigned_to, self.tal_g2)

    def test_talati_and_audit_cannot_manage_users(self):
        for u in (self.tal_g1, self.audit):
            self.login(u)
            self.client.post("/users/new/", self.user_form("hack", "TALATI", self.g))
        self.assertFalse(User.objects.filter(username="hack").exists())
