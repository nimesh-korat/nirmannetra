"""Train the "is this a work-site photo?" model (relevance check).

    python manage.py train_site_model --download            # fetch public training photos (~120 MB transfer) and train
    python manage.py train_site_model --data training_data   # retrain from folders: training_data/site/*.jpg, training_data/not_site/*.jpg
    python manage.py train_site_model --data training_data --from-db   # + officer-reviewed pilot photos

Positives ("site"): real construction-site photos (Ultralytics construction-ppe), concrete / road surface photos
(crack-seg), ImageNet site classes (dam, shovel, tractor, fence…), and the synthetic demo scenes.
Negatives ("not_site"): homes and everyday scenes (homeobjects-3K, COCO128), animals, documents, products, and one
photo per ImageNet class. Printer / monitor / photocopier / laptop / keyboard / TV / phone are deliberately kept OUT of
training and used only as a hold-out test — so the reported result shows it rejects devices it has never seen.
"""
import glob
import io
import json
import os
import random
import zipfile
from pathlib import Path

import cv2
import joblib
import numpy as np
from django.conf import settings
from django.core.management.base import BaseCommand
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split

from verification import scene, synth

REL = "https://github.com/ultralytics/assets/releases/download/v0.0.0/"
SOURCES = [  # (zip, how many, label, prefix)
    ("construction-ppe.zip", 350, "site", "ppe"), ("crack-seg.zip", 120, "site", "crack"),
    ("homeobjects-3K.zip", 260, "not_site", "home"), ("coco128.zip", 128, "not_site", "coco"),
    ("african-wildlife.zip", 80, "not_site", "wild"), ("signature.zip", 60, "not_site", "sig"),
    ("package-seg.zip", 80, "not_site", "pkg"), ("medical-pills.zip", 40, "not_site", "pill"),
]
INET_CLASSES = "https://raw.githubusercontent.com/raghakot/keras-vis/master/resources/imagenet_class_index.json"
INET_SAMPLE = "https://raw.githubusercontent.com/EliSchwartz/imagenet-sample-images/master/{w}_{l}.JPEG"
SITE_INET = {"dam", "breakwater", "stone wall", "worm fence", "chainlink fence", "lumbermill", "shovel", "plow", "tractor",
             "harvester", "thresher", "forklift", "water tower", "manhole cover", "steel arch bridge", "viaduct",
             "suspension bridge", "pole", "trailer truck", "tow truck", "half track"}
# ambiguous for rural works (houses, farmland, water bodies, tools found on sites…) — left out of training
AMBIG = {"lakeside", "seashore", "sandbar", "boathouse", "pier", "dock", "valley", "alp", "cliff", "promontory", "hay", "corn",
         "ear", "rapeseed", "barn", "thatch", "tile roof", "mobile home", "patio", "yurt", "prison", "castle", "palace", "church",
         "monastery", "mosque", "bell cote", "dome", "picket fence", "crane", "cliff dwelling", "greenhouse", "park bench",
         "street sign", "traffic light", "garbage truck", "pickup", "moving van", "minivan", "jeep", "go-kart", "golfcart",
         "snowplow", "racer", "sports car", "cab", "beach wagon", "convertible", "limousine", "car wheel", "fountain", "obelisk",
         "triumphal arch", "megalith", "planetarium", "library", "cinema", "grocery store", "bakery", "barbershop", "bookshop",
         "butcher shop", "confectionery", "shoe shop", "tobacco shop", "toyshop", "restaurant", "apiary", "solar dish",
         "drilling platform", "wreck", "crate", "barrel", "bucket", "hammer", "chain saw", "hatchet", "crowbar", "screwdriver",
         "power drill", "plunger", "swab", "broom", "vacuum", "lawn mower", "hard disc"}
HOLDOUT = {"printer", "monitor", "photocopier", "desktop computer", "laptop", "computer keyboard", "mouse", "television",
           "notebook", "screen", "home theater", "cellular telephone", "iPod", "remote control", "space bar",
           "typewriter keyboard", "modem", "projector", "web site"}


def _remote_zip(url):
    """Read members of a large remote zip with HTTP range requests (no full download)."""
    import requests
    real = requests.head(url, allow_redirects=True, timeout=30).url
    size = int(requests.head(real, timeout=30).headers["Content-Length"])

    class RF(io.RawIOBase):
        pos = 0
        def seekable(self): return True
        def readable(self): return True
        def tell(self): return self.pos
        def seek(self, off, wh=0):
            self.pos = off if wh == 0 else (self.pos + off if wh == 1 else size + off)
            return self.pos
        def readinto(self, b):
            if not len(b) or self.pos >= size:
                return 0
            end = min(size - 1, self.pos + len(b) - 1)
            r = requests.get(real, headers={"Range": f"bytes={self.pos}-{end}"}, timeout=90)
            r.raise_for_status()
            b[:len(r.content)] = r.content
            self.pos += len(r.content)
            return len(r.content)
    return zipfile.ZipFile(io.BufferedReader(RF(), buffer_size=1 << 18))


def download(root: Path, log):
    import requests
    for name, n, label, prefix in SOURCES:
        out = root / label
        out.mkdir(parents=True, exist_ok=True)
        if len(glob.glob(str(out / f"{prefix}_*"))) >= n:
            continue
        z = _remote_zip(REL + name)
        names = [x for x in z.namelist() if x.lower().endswith((".jpg", ".jpeg", ".png"))]
        random.Random(7).shuffle(names)
        for i, x in enumerate(names[:n]):
            (out / f"{prefix}_{i:03d}.jpg").write_bytes(z.read(x))
        log(f"  {name}: {min(n, len(names))} → {label}/")
    cls = requests.get(INET_CLASSES, timeout=60).json()
    hold = root / "holdout"
    for d in ("site", "not_site", "holdout"):
        (root / d).mkdir(parents=True, exist_ok=True)
    got = 0
    for k, (w, l) in cls.items():
        lab = l.replace("_", " ")
        if lab in AMBIG:
            continue
        dest = hold if lab in HOLDOUT else root / ("site" if lab in SITE_INET else "not_site")
        f = dest / f"inet_{int(k):04d}_{l}.jpg"
        if f.exists():
            continue
        r = requests.get(INET_SAMPLE.format(w=w, l=l), timeout=40)
        if r.ok:
            f.write_bytes(r.content); got += 1
    log(f"  ImageNet samples: {got} new")


class Command(BaseCommand):
    help = "Train the work-site relevance model (MobileNetV2 features + logistic regression)"

    def add_arguments(self, parser):
        parser.add_argument("--data", default=str(Path(settings.BASE_DIR) / "training_data"))
        parser.add_argument("--download", action="store_true")
        parser.add_argument("--synthetic", type=int, default=160, help="synthetic demo scenes added as 'site' (0 for the pilot)")
        parser.add_argument("--from-db", action="store_true", help="add officer-approved photos as 'site'")

    def handle(self, *a, **o):
        root = Path(o["data"])
        if o["download"]:
            self.stdout.write("Downloading public training photos…")
            download(root, self.stdout.write)
        if not scene._net():
            self.stderr.write(f"Missing {scene.ONNX}. Run: python manage.py setup_models")
            return
        X, y, src = [], [], []

        def add(img, label, s):
            if img is None:
                return
            f, _ = scene.embed(img)
            X.append(scene.head_features(f)[0]); y.append(label); src.append(s)

        for label, val in (("site", 1), ("not_site", 0)):
            for f in sorted(glob.glob(str(root / label / "*"))):
                add(cv2.imread(f), val, os.path.basename(f).split("_")[0])
        for i in range(o["synthetic"]):
            add(synth.draw_scene(synth.STAGES[i % 4], 70000 + i), 1, "synth")
        if o["from_db"]:
            from core.models import OfficerAction
            for act in OfficerAction.objects.filter(action="approve").select_related("photo"):
                if act.photo and not act.photo.note.startswith("planted"):
                    with act.photo.image.open("rb") as fh:
                        add(cv2.imdecode(np.frombuffer(fh.read(), np.uint8), cv2.IMREAD_COLOR), 1, "pilot")
        if len(set(y)) < 2:
            self.stderr.write(f"Need both {root}/site and {root}/not_site images (or use --download)")
            return
        X, y, src = np.array(X), np.array(y), np.array(src)
        self.stdout.write(f"{len(y)} photos ({y.sum()} site, {len(y) - y.sum()} not site)")
        Xtr, Xte, ytr, yte, _, ste = train_test_split(X, y, src, test_size=0.3, random_state=0, stratify=src)
        m = LogisticRegression(C=3, max_iter=4000, class_weight="balanced").fit(Xtr, ytr)
        p = m.predict_proba(Xte)[:, 1]
        thr = settings.NN["SITE_MIN_P"]
        metrics = {
            "holdout_accuracy": round(float(((p >= 0.5) == yte).mean()), 3),
            "site_photos_accepted": round(float((p[yte == 1] >= thr).mean()), 3),
            "non_site_rejected": round(float((p[yte == 0] < thr).mean()), 3),
            "by_source": {s: round(float(((p[ste == s] >= 0.5) == yte[ste == s]).mean()), 2) for s in sorted(set(ste))},
        }
        unseen = {}
        for f in sorted(glob.glob(str(root / "holdout" / "*"))):
            ok, _, ex = check_with(m, cv2.imread(f))
            unseen[os.path.basename(f)[10:-4].replace("_", " ")] = {"p_site": round(ex["p_site"], 2), "rejected": not ok}
        metrics["never_seen_devices"] = unseen
        final = LogisticRegression(C=3, max_iter=4000, class_weight="balanced").fit(X, y)
        from verification import portable
        portable.save(scene.HEAD, {"model": portable.LogReg.from_sklearn(final)}, {"metrics": metrics, "n": int(len(y))})
        scene._head.cache_clear()
        scene._head.cache_clear()
        (Path(settings.NN["MODEL_DIR"]) / "site_metrics.json").write_text(json.dumps(metrics, indent=2))
        self.stdout.write(json.dumps({k: v for k, v in metrics.items() if k != "never_seen_devices"}, indent=1))
        if unseen:
            rej = sum(v["rejected"] for v in unseen.values())
            self.stdout.write(f"Never-seen devices rejected: {rej}/{len(unseen)} — " +
                              ", ".join(f"{k} {v['p_site']}" for k, v in unseen.items()))
        self.stdout.write(self.style.SUCCESS(f"Saved {scene.HEAD}"))


def check_with(model, bgr):
    feat, probs = scene.embed(bgr)
    p = float(model.predict_proba(scene.head_features(feat))[0][1])
    return scene.decide(p, probs)
