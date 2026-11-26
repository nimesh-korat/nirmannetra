"""Unit tests for the explainable checks (no database needed)."""
from datetime import datetime, timedelta, timezone as tz
from types import SimpleNamespace

from django.test import SimpleTestCase

from verification import checks, synth


def work(**kw):
    d = dict(sanctioned_lat=22.0, sanctioned_lng=71.6, end_lat=None, end_lng=None, geofence_m=100)
    d.update(kw)
    return SimpleNamespace(**d)


class LocationTests(SimpleTestCase):
    def test_inside_point_fence(self):
        ok, _, x = checks.check_location(22.0003, 71.6, 8, work())
        self.assertTrue(ok); self.assertLess(x["distance_m"], 40)

    def test_outside_fence(self):
        ok, msg, _ = checks.check_location(22.02, 71.6, 8, work())
        self.assertFalse(ok); self.assertIn("outside", msg)

    def test_bad_accuracy(self):
        ok, msg, _ = checks.check_location(22.0, 71.6, 80, work())
        self.assertFalse(ok); self.assertIn("accuracy", msg)

    def test_linear_corridor(self):
        w = work(end_lat=22.01, end_lng=71.6)  # ~1.1 km road going north
        self.assertTrue(checks.check_location(22.005, 71.6003, 5, w)[0])   # mid-road, 30 m off
        self.assertFalse(checks.check_location(22.005, 71.61, 5, w)[0])    # 1 km east


class TimeTests(SimpleTestCase):
    now = datetime(2026, 11, 25, 12, tzinfo=tz.utc)

    def test_offline_sync_ok(self):
        self.assertTrue(checks.check_time(self.now - timedelta(hours=6), self.now, True, 48, now=self.now)[0])

    def test_old_photo(self):
        self.assertFalse(checks.check_time(self.now - timedelta(days=9), self.now, True, 48, now=self.now)[0])

    def test_gallery(self):
        self.assertFalse(checks.check_time(self.now, self.now, False, 48, now=self.now)[0])

    def test_clock_tamper(self):
        self.assertFalse(checks.check_time(self.now + timedelta(hours=2), self.now, True, 48, now=self.now)[0])


class QualityTests(SimpleTestCase):
    def setUp(self):
        self.img = synth.draw_scene("foundation", seed=11)

    def test_clean(self):
        self.assertTrue(checks.check_quality(self.img)[0])

    def test_blurry_dark_screen(self):
        self.assertIn("blurry", checks.check_quality(synth.make_blurry(self.img))[1])
        self.assertIn("dark", checks.check_quality(synth.make_dark(self.img))[1])
        self.assertIn("screen", checks.check_quality(synth.make_screen_photo(self.img))[1])


class ReuseTests(SimpleTestCase):
    def test_near_duplicate_detected_distinct_not(self):
        orig = synth.draw_scene("concrete", seed=3)
        other = synth.draw_scene("concrete", seed=4)
        dup = synth.make_near_duplicate(orig, seed=1)
        store = {"orig": orig, "other": other}
        cands = [(k, "", checks.phash_of(v), k) for k, v in store.items()]
        ok, msg, x = checks.check_reuse("sha-x", checks.phash_of(dup), cands, bgr=dup, load_bgr=lambda k: store[k])
        self.assertFalse(ok); self.assertEqual(x["reuse_of"], "orig")
        ok, _, _ = checks.check_reuse("sha-y", checks.phash_of(other), [cands[0]], bgr=other, load_bgr=lambda k: store[k])
        self.assertTrue(ok)

    def test_exact_copy(self):
        ok, msg, _ = checks.check_reuse("abc", "0" * 64, [("p", "abc", "f" * 64, "BT-1")])
        self.assertFalse(ok); self.assertIn("Exact", msg)


class SceneTests(SimpleTestCase):
    def test_site_vs_not_site(self):
        from sklearn.datasets import load_sample_image
        import cv2
        from verification import scene
        if not scene.available():
            self.skipTest("scene model not installed")
        self.assertTrue(scene.check_site(synth.draw_scene("concrete", seed=5))[0])
        for name in ("flower.jpg", "china.jpg"):
            ok, msg, x = scene.check_site(cv2.cvtColor(load_sample_image(name), cv2.COLOR_RGB2BGR))
            self.assertFalse(ok, name); self.assertIn("looks like", msg)
