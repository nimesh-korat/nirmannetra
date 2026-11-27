"""Train the blur and photo-of-a-screen detectors.

    python manage.py train_quality_models --data training_data        # folder from `train_site_model --download`

Positives are made from REAL site photos: each is re-blurred (motion / out-of-focus / soft) or re-photographed off a
simulated display (sub-pixel R|G|B grid → moiré, perspective, glare, with or without the laptop frame and keyboard).
Real ImageNet photos of laptops, monitors, TVs and phones are added as screen positives. 30 % of the photos are held
out and the thresholds are set so that ≤ 2 % of genuine sharp site photos are flagged.
"""
import glob
import json
import math
import random
from pathlib import Path

import cv2
import joblib
import numpy as np
from django.conf import settings
from django.core.management.base import BaseCommand
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.linear_model import LogisticRegression

from verification import quality, scene, synth

SCREEN_CLASSES = ("laptop", "monitor", "notebook", "desktop_computer", "television", "screen", "web_site",
                  "cellular_telephone", "hand-held_computer", "iPod", "home_theater")


# ------------------------------------------------------------------ simulations (also used by tests)

def subpixel_panel(img, pitch):
    h, w = img.shape[:2]
    sw, sh = max(8, int(w / pitch)), max(8, int(h / pitch))
    small = cv2.resize(img, (sw, sh), interpolation=cv2.INTER_AREA)
    big = cv2.resize(small, (sw * 3, sh * 3), interpolation=cv2.INTER_NEAREST).astype(np.float32)
    mask = np.zeros_like(big)
    mask[:, 0::3, 2] = 1; mask[:, 1::3, 1] = 1; mask[:, 2::3, 0] = 1
    mask[2::3, :, :] *= 0.35
    return np.clip(big * mask * 2.2, 0, 255).astype(np.uint8)


def photo_of_screen(img, rnd, frame):
    h, w = 720, 960
    panel = subpixel_panel(cv2.resize(img, (w, h)), rnd.uniform(1.4, 3.4))
    ph, pw = panel.shape[:2]
    src = np.float32([[0, 0], [pw, 0], [pw, ph], [0, ph]])
    j = lambda a: rnd.uniform(-a, a)
    if frame:
        m = rnd.uniform(0.06, 0.2)
        dst = np.float32([[w * m + j(30), h * m * .7 + j(20)], [w * (1 - m) + j(30), h * m * .7 + j(20)],
                          [w * (1 - m * .8) + j(30), h * (1 - m * 1.6) + j(20)], [w * m * .8 + j(30), h * (1 - m * 1.6) + j(20)]])
        bg = np.full((h, w, 3), rnd.randint(15, 90), np.uint8)
        kb = int(h * (1 - m * 1.2)); bg[kb:] = rnd.randint(90, 180)
        for x in range(int(w * .15), int(w * .85), 38):
            cv2.rectangle(bg, (x, kb + 12), (x + 30, kb + 40), (40, 40, 40), -1)
    else:
        dst = np.float32([[j(40) - 40, j(30) - 30], [w + 40 + j(40), j(30) - 30], [w + 40 + j(40), h + 30 + j(30)], [j(40) - 40, h + 30 + j(30)]])
        bg = np.zeros((h, w, 3), np.uint8)
    M = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(panel, M, (w, h))
    mask = cv2.warpPerspective(np.ones((ph, pw), np.uint8), M, (w, h)) > 0
    out = bg.copy(); out[mask] = warped[mask]
    ov = out.copy()
    cv2.ellipse(ov, (int(w * rnd.uniform(.2, .8)), int(h * rnd.uniform(.2, .6))), (int(w * .3), int(h * .12)), rnd.uniform(-30, 30), 0, 360, (255, 255, 255), -1)
    a = rnd.uniform(.03, .2)
    out = cv2.addWeighted(ov, a, out, 1 - a, 0)
    out = np.clip(out.astype(np.float32) * np.array([rnd.uniform(1, 1.15), 1, rnd.uniform(.85, 1)]) + np.random.normal(0, rnd.uniform(1, 4), out.shape), 0, 255).astype(np.uint8)
    out = cv2.GaussianBlur(out, (3, 3), rnd.uniform(0.3, 1.0))
    return cv2.imdecode(cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, rnd.randint(75, 92)])[1], 1)


def blurred(img, rnd, mode=None):
    mode = mode or rnd.choice(["motion", "defocus", "gauss"])
    s = 960 / max(img.shape[:2]); img = cv2.resize(img, None, fx=s, fy=s)
    if mode == "motion":
        k = rnd.choice([11, 15, 19, 25]); ker = np.zeros((k, k), np.float32); c = k // 2; a = math.radians(rnd.uniform(0, 180))
        cv2.line(ker, (int(c - c * math.cos(a)), int(c - c * math.sin(a))), (int(c + c * math.cos(a)), int(c + c * math.sin(a))), 1, 1)
        out = cv2.filter2D(img, -1, ker / ker.sum())
    elif mode == "defocus":
        r = rnd.choice([4, 6, 8, 11]); ker = np.zeros((2 * r + 1, 2 * r + 1), np.float32); cv2.circle(ker, (r, r), r, 1, -1)
        out = cv2.filter2D(img, -1, ker / ker.sum())
    else:
        out = cv2.GaussianBlur(img, (0, 0), rnd.choice([2.5, 3.5, 5.0]))
    out = np.clip(out.astype(np.float32) + np.random.normal(0, rnd.uniform(1, 3), out.shape), 0, 255).astype(np.uint8)
    return cv2.imdecode(cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 88])[1], 1)


def as_phone_jpeg(img):
    s = 960 / max(img.shape[:2])
    img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else img
    return cv2.imdecode(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])[1], 1)


class Command(BaseCommand):
    help = "Train blur and photo-of-a-screen detectors on real site photos"

    def add_arguments(self, parser):
        parser.add_argument("--data", default=str(Path(settings.BASE_DIR) / "training_data"))
        parser.add_argument("--seed", type=int, default=3)

    def handle(self, *a, **o):
        rnd = random.Random(o["seed"]); np.random.seed(o["seed"])
        root = Path(o["data"])
        real = sorted(glob.glob(str(root / "site" / "ppe_*"))) + sorted(glob.glob(str(root / "site" / "crack_*"))) + sorted(glob.glob(str(root / "site" / "extra_*")))
        rnd.shuffle(real)
        if len(real) < 50:
            self.stderr.write(f"Need real site photos in {root}/site (run: python manage.py train_site_model --download)")
            return
        cut = int(len(real) * 0.7)
        split = {"train": real[:cut], "test": real[cut:]}
        screens = []
        for c in SCREEN_CLASSES:
            screens += glob.glob(str(root / "holdout" / f"*_{c}.jpg")) + glob.glob(str(root / "not_site" / f"*_{c}.jpg"))
        demo = [synth.draw_scene(synth.STAGES[i % 4], 81000 + i) for i in range(260)]   # demo drawings are sharp too

        def build(files, extra_sharp=()):
            B, yb, S, ys = [], [], [], []
            for f in files:
                img = cv2.imread(f)
                if img is None:
                    continue
                sharp = as_phone_jpeg(img)
                B.append(quality.blur_features(sharp)); yb.append(0)
                B.append(quality.blur_features(blurred(img, rnd))); yb.append(1)
                # slightly soft is still acceptable (older phones, light haze, small hand movement)
                soft = cv2.GaussianBlur(sharp, (0, 0), rnd.uniform(0.6, 1.4)) if rnd.random() < 0.6 else \
                    cv2.filter2D(sharp, -1, np.ones((1, 5), np.float32) / 5)
                B.append(quality.blur_features(soft)); yb.append(0)
                for x, lab in ((sharp, 0), (photo_of_screen(img, rnd, rnd.random() < 0.5), 1)):
                    feat, _ = scene.embed(x)
                    S.append(np.concatenate([scene.head_features(feat)[0], quality.screen_fft_features(x)])); ys.append(lab)
            for img in extra_sharp:   # demo drawings: sharp and not screens; their screen photos are screens
                B.append(quality.blur_features(img)); yb.append(0)
                for x, lab in ((img, 0), (photo_of_screen(img, rnd, rnd.random() < 0.5), 1)):
                    feat, _ = scene.embed(x)
                    S.append(np.concatenate([scene.head_features(feat)[0], quality.screen_fft_features(x)])); ys.append(lab)
            return np.array(B), np.array(yb), np.array(S), np.array(ys)

        self.stdout.write(f"Building features: {len(split['train'])} train / {len(split['test'])} test real site photos, {len(screens)} real device photos…")
        Btr, ybtr, Str, ystr = build(split["train"], demo[:200])
        for f in screens[: int(len(screens) * 0.6)]:
            img = cv2.imread(f); feat, _ = scene.embed(img)
            Str = np.vstack([Str, np.concatenate([scene.head_features(feat)[0], quality.screen_fft_features(img)])]); ystr = np.append(ystr, 1)
        Bte, ybte, Ste, yste = build(split["test"], demo[200:])

        blur_m = GradientBoostingClassifier(n_estimators=250, max_depth=3, random_state=0).fit(Btr, ybtr)
        nf = Str.shape[1] - 10
        scale = 0.15  # bring the 10 FFT features to the size of the L2-normalised deep features
        Str[:, nf:] *= scale; Ste[:, nf:] *= scale
        screen_m = LogisticRegression(C=2.0, max_iter=5000, class_weight="balanced").fit(Str, ystr)

        def pick(model, X, y, fpr=0.02):
            p = model.predict_proba(X)[:, 1]
            thr = float(np.quantile(p[y == 0], 1 - fpr))
            thr = min(max(thr, 0.35), 0.9)
            return thr, float((p[y == 1] >= thr).mean()), float((p[y == 0] >= thr).mean())

        bt, b_rec, b_fp = pick(blur_m, Bte, ybte)
        st, s_rec, s_fp = pick(screen_m, Ste, yste)
        unseen = []
        for f in screens[int(len(screens) * 0.6):]:
            img = cv2.imread(f); feat, _ = scene.embed(img)
            x = np.concatenate([scene.head_features(feat)[0], quality.screen_fft_features(img) * scale]).reshape(1, -1)
            unseen.append((Path(f).stem[10:] if Path(f).stem.startswith("inet_") else Path(f).stem, round(float(screen_m.predict_proba(x)[0][1]), 2)))
        metrics = {"blur": {"threshold": round(bt, 3), "blurry_caught": round(b_rec, 3), "sharp_flagged": round(b_fp, 3)},
                   "screen": {"threshold": round(st, 3), "screen_photos_caught": round(s_rec, 3), "real_photos_flagged": round(s_fp, 3),
                              "unseen_real_devices": unseen},
                   "test_photos": len(split["test"])}
        # refit on everything for the shipped model
        blur_m = GradientBoostingClassifier(n_estimators=250, max_depth=3, random_state=0).fit(np.vstack([Btr, Bte]), np.concatenate([ybtr, ybte]))
        screen_m = LogisticRegression(C=2.0, max_iter=5000, class_weight="balanced").fit(np.vstack([Str, Ste]), np.concatenate([ystr, yste]))
        from verification import portable
        portable.save(quality.HEADS, {"blur": portable.GBTrees.from_sklearn(blur_m), "screen": portable.LogReg.from_sklearn(screen_m)},
                      {"blur_threshold": float(bt), "screen_threshold": float(st), "fft_scale": float(scale), "metrics": metrics})
        quality.heads.cache_clear()
        quality.heads.cache_clear()
        (Path(settings.NN["MODEL_DIR"]) / "quality_metrics.json").write_text(json.dumps(metrics, indent=2))
        self.stdout.write(json.dumps(metrics, indent=1))
        self.stdout.write(self.style.SUCCESS(f"Saved {quality.HEADS}"))
