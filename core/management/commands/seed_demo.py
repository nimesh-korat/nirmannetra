"""Seed a realistic Botad pilot: users, sites, step-by-step photo sets, reviews, planted errors, notifications.

    python manage.py seed_demo
    python manage.py seed_demo --works 24        # smaller / faster

Every site follows the fixed sequence (14 steps, 3 photos per step). Sites are seeded at different points:
completed, approved up to some step, a set awaiting review (AI passed or AI flagged), a re-take requested, or new.
Planted errors (one photo of a pending set): wrong location · old photo · reused photo · blurry · dark ·
photo of a screen · not a work site (flower) · wrong stage. Village names are illustrative — confirm with DDO Botad.
"""
import math
import random
import shutil
from datetime import timedelta

import cv2
import numpy as np
from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.api import review_submission
from core.models import (AuditLog, Notification, OfficerAction, Photo, Profile, Scheme, Submission, Taluka, Verification, Village,
                         Work)
from core.sequence import STEPS, target_point
from verification import ml, synth
from verification.pipeline import finalize_submission, fingerprint, verify_photo

TALUKAS = {
    "Botad": ("બોટાદ", 22.170, 71.668, [("Paliyad", "પાળિયાદ"), ("Hadadad", "હડદડ"), ("Tatana", "તતાણા")]),
    "Barwala": ("બરવાળા", 22.152, 71.897, [("Rojid", "રોજીદ"), ("Khambhada", "ખાંભડા"), ("Navda", "નાવડા")]),
    "Gadhada": ("ગઢડા", 21.968, 71.577, [("Ugamedi", "ઉગામેડી"), ("Dhrufaniya", "ધ્રુફણિયા"), ("Ningala", "નીંગાળા")]),
    "Ranpur": ("રાણપુર", 22.373, 71.718, [("Alau", "અળાઉ"), ("Devaliya", "દેવળિયા"), ("Nagnesh", "નાગનેશ")]),
}
SCHEMES = [("MGNREGA", "Mahatma Gandhi NREGA"), ("15FC", "15th Finance Commission grants"), ("PMAY-G", "PM Awas Yojana — Gramin")]
TYPES = {"MGNREGA": [("Farm pond", 60), ("Check dam", 80), ("Road", 80), ("Nala deepening", 80)],
         "15FC": [("CC road", 70), ("Water tank", 60), ("Community hall", 60)], "PMAY-G": [("Housing", 50)]}
TALATIS = {"Botad": [("Ramesh", "Parmar"), ("Kiran", "Solanki")], "Barwala": [("Jignesh", "Makwana"), ("Hetal", "Rathod")],
           "Gadhada": [("Bhavesh", "Chauhan"), ("Nisha", "Vaghela")], "Ranpur": [("Mahesh", "Gohil"), ("Priya", "Dabhi")]}
TDOS = {"Botad": ("Harshad", "Patel"), "Barwala": ("Meena", "Joshi"), "Gadhada": ("Vikram", "Desai"), "Ranpur": ("Sunil", "Trivedi")}
INSTRUCTIONS = ["Side {s} is blurry — hold the phone steady and take it again in daylight.",
                "Side {s} was taken from far away. Stand at the {pos} point of the work and show the full width.",
                "Side {s} does not show the {stage} work clearly. Take it from the other bank so the work is visible."]


def offset(lat, lng, dx_m, dy_m):
    return lat + dy_m / 111320.0, lng + dx_m / (111320.0 * math.cos(math.radians(lat)))


def jpg(img):
    return ContentFile(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes())


class Command(BaseCommand):
    help = "Create the Botad demo: users, sites, step-by-step photo sets with reviews and planted errors."

    def add_arguments(self, parser):
        parser.add_argument("--works", type=int, default=32)
        parser.add_argument("--seed", type=int, default=2026)

    def handle(self, *args, **o):
        ml.train_all()
        with transaction.atomic():  # all or nothing: a failed seed never leaves half a demo behind
            self._seed(o)

    def _seed(self, o):
        self.rnd = rnd = random.Random(o["seed"])
        self.seed = o["seed"] * 100
        now = self.now = timezone.now()

        self.stdout.write("Resetting demo data…")
        for M in (Notification, OfficerAction, Verification, Photo, Submission, AuditLog, Work, Profile, Village, Taluka, Scheme):
            M.objects.all().delete()
        User.objects.filter(is_superuser=False).delete()
        from core.storage import delete_prefix
        delete_prefix("photos"); delete_prefix("thumbs")

        # ---------------- users
        def mk(uname, first, last, role, taluka=None, phone="", desig="", creator=None):
            u, _ = User.objects.get_or_create(username=uname)
            u.first_name, u.last_name, u.is_active = first, last, True
            u.is_staff = u.is_superuser = uname == "admin"
            u.email = f"{uname}@botad.gov.in.example" if uname != "admin" else ""
            u.set_password("demo1234"); u.save()
            if role:
                Profile.objects.update_or_create(user=u, defaults=dict(role=role, taluka=taluka, phone=phone, designation=desig, created_by=creator))
            return u
        mk("admin", "Admin", "", None)
        ddo = mk("ddo", "DDO", "Botad", "DDO", phone="9876500001", desig="District Development Officer, Botad")
        mk("audit", "Audit", "& Vigilance", "AUDIT", creator=ddo)
        schemes = {c: Scheme.objects.create(code=c, name=n) for c, n in SCHEMES}
        villages, self.tdo, talatis = [], {}, {}
        for ti, (tname, (tgu, lat, lng, vs)) in enumerate(TALUKAS.items()):
            t = Taluka.objects.create(name=tname, name_gu=tgu)
            fn, ln = TDOS[tname]
            self.tdo[t.pk] = mk(f"tdo_{tname.lower()}", fn, ln, "TDO", t, f"98250{ti + 1:05d}", f"Taluka Development Officer, {tname}", ddo)
            vobjs = []
            for i, (vn, vgu) in enumerate(vs):
                a = 2 * math.pi * i / len(vs) + rnd.random()
                vlat, vlng = offset(lat, lng, 6000 * math.cos(a), 6000 * math.sin(a))
                v = Village.objects.create(taluka=t, name=vn, name_gu=vgu); vobjs.append(v); villages.append((v, vlat, vlng))
            for i, (fn2, ln2) in enumerate(TALATIS[tname]):
                talatis.setdefault(t.pk, []).append(mk(f"talati_{tname.lower()}" + ("" if i == 0 else "2"), fn2, ln2, "TALATI", t,
                                                       f"9{rnd.randint(100000000, 999999999)}", f"Talati-cum-Mantri, {vobjs[i].name}", self.tdo[t.pk]))

        # ---------------- sites
        works = []
        for k in range(o["works"]):
            v, vlat, vlng = villages[k % len(villages)]
            sc = ["MGNREGA", "MGNREGA", "15FC", "PMAY-G"][k % 4]
            wtype, fence = rnd.choice(TYPES[sc])
            lat, lng = offset(vlat, vlng, rnd.uniform(-900, 900), rnd.uniform(-900, 900))
            end = None
            if wtype in ("Road", "CC road"):
                ang, L = rnd.uniform(0, 2 * math.pi), rnd.uniform(700, 1500)
                end = offset(lat, lng, L * math.cos(ang), L * math.sin(ang))
            w = Work.objects.create(work_id=f"BT-{300 + k * 7:04d}", title=f"{wtype}, {v.name}", scheme=schemes[sc], village=v, work_type=wtype,
                                    sanctioned_lat=lat, sanctioned_lng=lng, end_lat=end[0] if end else None, end_lng=end[1] if end else None,
                                    geofence_m=fence, sanctioned_amount=rnd.choice([180000, 240000, 320000, 450000, 650000, 1200000]),
                                    assigned_to=talatis[v.taluka_id][(k // len(villages)) % 2])
            Work.objects.filter(pk=w.pk).update(created_at=now - timedelta(days=150))
            w.refresh_from_db(); works.append(w)

        # ---------------- what state each site is in (deterministic story)
        PLANTS = ["location", "old", "reuse", "blurry", "laptop", "night", "screen", "not_site", "stage", "dark", "reuse"]
        plan = []
        for i, w in enumerate(works):
            r = i % 8
            if r == 0: plan.append(("closed", 14, None))
            elif r in (1, 4): plan.append(("pending_ok", rnd.randint(1, 10), None))
            elif r in (2, 5, 6, 7) and i % 16 != 7: plan.append(("pending_flag", rnd.randint(1, 9), None))
            elif r == 3: plan.append(("recapture", rnd.randint(1, 8), None))
            else: plan.append(("capture", rnd.randint(0, 9), None))
        flag_i = 0
        for i, (kind, n, _) in enumerate(plan):
            if kind == "pending_flag":
                plan[i] = (kind, n, PLANTS[flag_i % len(PLANTS)]); flag_i += 1

        self.stdout.write(f"Creating step-by-step photo sets for {len(works)} sites (≈{sum(p[1] for p in plan) * 3} photos)…")
        # reuse plants need donor photos → do those sites last
        order = sorted(range(len(works)), key=lambda i: plan[i][2] == "reuse")
        for i in order:
            w, (kind, n_approved, plant) = works[i], plan[i]
            tdo = self.tdo[w.village.taluka_id]
            day0 = now - timedelta(days=140)
            span = 130 / max(n_approved + 1, 1)
            for seq in range(min(n_approved, len(STEPS))):
                when = day0 + timedelta(days=span * (seq + 1), hours=rnd.uniform(8, 16))
                sub = self.make_set(w, seq, when)
                review_submission(sub, tdo, "approve")
            w.refresh_from_db()
            if kind in ("pending_ok", "pending_flag", "recapture") and w.current_seq < len(STEPS):
                when = now - timedelta(hours=rnd.uniform(3, 60))
                sub = self.make_set(w, w.current_seq, when, plant=plant)
                if kind == "recapture":
                    side = rnd.randint(1, 3)
                    st, pos = STEPS[w.current_seq]
                    review_submission(sub, tdo, "recapture", [side], rnd.choice(INSTRUCTIONS).format(s=side, pos=pos, stage=st))
        # a few brand-new sites waiting for the TDO to assign a Talati
        for i, (tname, vi) in enumerate([("Botad", 0), ("Gadhada", 1), ("Ranpur", 2)]):
            v = Village.objects.filter(taluka__name=tname)[vi]
            base = v.works.first() or Work.objects.filter(village__taluka__name=tname).first()
            lat0, lng0 = (base.sanctioned_lat, base.sanctioned_lng) if base else TALUKAS[tname][1:3]
            Work.objects.create(work_id=f"BT-{700 + i:04d}", title=f"Farm pond, {v.name} (new)", scheme=schemes["MGNREGA"], village=v,
                                work_type="Farm pond", sanctioned_lat=lat0 + 0.004, sanctioned_lng=lng0 + 0.003,
                                geofence_m=60, sanctioned_amount=240000)
        # history is "read"; only what still needs attention stays unread (sets to review, re-takes, new sites)
        Notification.objects.update(read_at=now)
        for sub in Submission.objects.filter(status="pending"):
            Notification.objects.filter(link=f"/review/{sub.pk}/").update(read_at=None)
        for sub in Submission.objects.filter(status="recapture"):
            Notification.objects.filter(user=sub.work.assigned_to, work=sub.work, kind="recapture").update(read_at=None)
        self.stdout.write(self.style.SUCCESS(
            f"Done: {Work.objects.count()} sites · {Submission.objects.count()} photo sets · {Photo.objects.count()} photos · "
            f"{Submission.objects.filter(status='pending').count()} awaiting review "
            f"({Submission.objects.filter(status='pending', ai_flagged=True).count()} AI-flagged) · "
            f"{Submission.objects.filter(status='recapture').count()} re-take requested.\n"
            f"Login (password demo1234): ddo · tdo_botad / tdo_barwala / tdo_gadhada / tdo_ranpur · "
            f"talati_<taluka> and talati_<taluka>2 · audit · admin"))

    # ------------------------------------------------------------------
    def daytime(self, dt):
        """Same day, between 09:00 and 16:00 local time, never in the future."""
        loc = timezone.localtime(dt).replace(hour=self.rnd.randint(9, 15), minute=self.rnd.randint(0, 59))
        while loc > self.now - timedelta(minutes=30):
            loc -= timedelta(days=1)
        return loc

    def make_set(self, w, seq, when, plant=None):
        rnd = self.rnd
        when = self.daytime(when)
        st, pos = STEPS[seq]
        sub = Submission.objects.create(work=w, seq=seq, stage=st, position=pos, submitted_by=w.assigned_to, submitted_at=when,
                                        client_uuid=f"seed-{w.work_id}-{seq}")
        bad_side = rnd.randint(1, 3) if plant else None
        photos = []
        for side in (1, 2, 3):
            self.seed += 1
            img = synth.draw_scene(st, seed=self.seed)
            note = f"true_stage:{st}"
            tlat, tlng, kind = target_point(w, pos)
            if kind == "alignment":
                tlat, tlng, _ = target_point(w, "middle")
            ang = 2 * math.pi * side / 3
            r = w.geofence_m * rnd.uniform(0.15, 0.45)
            lat, lng = offset(tlat, tlng, r * math.cos(ang), r * math.sin(ang))  # three different sides of the site
            cap = when - timedelta(minutes=(3 - side) * 2 + rnd.uniform(0, 1))
            upl = min(when + (timedelta(hours=rnd.uniform(1.5, 5)) if rnd.random() < 0.3 else timedelta(minutes=rnd.uniform(1, 20))), self.now)
            in_app, acc = True, rnd.uniform(4, 14)
            if side == bad_side:
                if plant == "location":
                    lat, lng = offset(tlat, tlng, rnd.choice([-1, 1]) * rnd.uniform(1200, 3000), rnd.uniform(-600, 600)); note = "planted:location"
                elif plant == "old":
                    cap = upl - timedelta(days=9, hours=2); note = "planted:old"
                elif plant == "blurry":
                    img = synth.make_blurry(img); note = "planted:blurry"
                elif plant == "dark":
                    img = synth.make_dark(img); note = "planted:dark"
                elif plant == "screen":
                    img = synth.make_screen_photo(img, self.seed); note = "planted:screen"; in_app = False
                elif plant == "laptop":   # camera pointed at a laptop showing a site photo (in-app camera, right place & time)
                    from core.management.commands.train_quality_models import photo_of_screen
                    img = photo_of_screen(img, rnd, frame=rnd.random() < 0.5); note = "planted:laptop"
                elif plant == "night":    # taken at 21:30 with the phone's night mode
                    loc = timezone.localtime(cap).replace(hour=21, minute=30)
                    cap = loc if loc < self.now else loc - timedelta(days=1)
                    upl = min(cap + timedelta(minutes=12), self.now)
                    f = (img.astype(np.float32) / 255) ** 2.2 * 0.5 * np.array([0.7, 0.9, 1.25])
                    img = np.clip((f * 3.0 + np.random.normal(0, 0.04, f.shape)) * 255, 0, 255).astype(np.uint8); note = "planted:night"
                elif plant == "not_site":
                    from sklearn.datasets import load_sample_image
                    img = cv2.cvtColor(load_sample_image("flower.jpg"), cv2.COLOR_RGB2BGR); note = "planted:not_site"
                elif plant == "stage":
                    img = synth.draw_scene("excavation" if st != "excavation" else "completed", seed=self.seed); note = "planted:stage"
                elif plant == "reuse":
                    donor = Photo.objects.exclude(work=w).filter(note__startswith="true_stage").order_by("?").first()
                    if donor:
                        data = donor.image.open("rb").read(); donor.image.close()
                        img = synth.make_near_duplicate(cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR), self.seed)
                        note = "planted:reuse"
                        upl = max(upl, donor.uploaded_at + timedelta(hours=2))
            p = Photo(work=w, submission=sub, side=side, reported_stage=st, angle=pos, lat=lat, lng=lng, gps_accuracy_m=round(acc, 1),
                      captured_at=cap, uploaded_at=upl, captured_in_app=in_app, note=note, uploaded_by=w.assigned_to)
            p.image.save(f"{w.work_id}_{seq}_{side}.jpg", jpg(img), save=False)
            p.save()
            fingerprint(p, img)
            photos.append(p)
        for p in photos:
            verify_photo(p)
        finalize_submission(sub)
        from core import notify
        notify.submitted(sub)
        return sub
