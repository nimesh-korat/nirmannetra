"""ML components named in the synopsis.

* Random Forest (stage)  — 4 PS stages from colour / texture / edge features (+ YOLO object counts when available)
* Random Forest (risk)   — probability that a photo is misleading, from the check outputs
* K-Means (GPS)          — finds photos bunched at one corner of a linear work or far from the rest
* YOLO (optional)        — site objects & scene, if `ultralytics` and weights are installed
"""
import json
import math
from functools import lru_cache
from pathlib import Path

import cv2
import joblib
import numpy as np
from django.conf import settings
from sklearn.cluster import KMeans
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split

from .synth import STAGES, draw_scene

MODEL_DIR = Path(settings.NN["MODEL_DIR"])
STAGE_MODEL = MODEL_DIR / "stage_rf.joblib"
RISK_MODEL = MODEL_DIR / "risk_rf.joblib"
METRICS = MODEL_DIR / "metrics.json"


# ------------------------------------------------------------------ features

def _ratio(mask):
    return float(mask.mean())


def image_features(bgr):
    """Compact, explainable descriptor (~70 dims)."""
    img = cv2.resize(bgr, (256, 192))
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    H, S, V = hsv[..., 0], hsv[..., 1], hsv[..., 2]

    hist = cv2.calcHist([hsv], [0, 1], None, [8, 4], [0, 180, 0, 256]).ravel()
    hist = hist / (hist.sum() + 1e-6)

    # material masks
    soil = (H >= 5) & (H <= 25) & (S > 60) & (V > 60)
    dark_soil = (H >= 5) & (H <= 25) & (S > 40) & (V < 140)
    grey = (S < 30) & (V > 110) & (V < 220)          # concrete / plaster
    brick = ((H <= 8) | (H >= 170)) & (S > 80)        # red brick / tiles
    sky = (H >= 90) & (H <= 130) & (V > 150)
    green = (H >= 35) & (H <= 85) & (S > 50)
    wall = (S < 70) & (V > 170)
    masks = [soil, dark_soil, grey, brick, sky, green, wall]
    mask_feats = [_ratio(m) for m in masks]

    # where the materials sit (lower / middle band)
    band_feats = []
    for y0, y1 in [(64, 128), (128, 192)]:
        for m in (dark_soil, grey, brick, wall):
            band_feats.append(_ratio(m[y0:y1]))

    # edges & line orientation (rebar = vertical thin lines, courses = horizontal)
    edges = cv2.Canny(gray, 60, 160)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    vert = float((np.abs(gx) > 2 * np.abs(gy) + 20).mean())
    horiz = float((np.abs(gy) > 2 * np.abs(gx) + 20).mean())
    grid_edges = [float(edges[y:y + 64, x:x + 64].mean() / 255) for y in range(0, 192, 64) for x in range(0, 256, 64)]

    stats = [float(gray.mean() / 255), float(gray.std() / 128), float(S.mean() / 255), float(V.std() / 128)]
    return np.array(list(hist) + mask_feats + band_feats + [vert, horiz] + grid_edges + stats, dtype=np.float32)


def scene_composition(bgr):
    """Human-readable scene summary shown next to the YOLO boxes (works without YOLO)."""
    f = image_features(bgr)
    names = ["soil", "excavated soil", "concrete/plaster", "brick", "sky", "vegetation", "finished wall"]
    vals = f[32:39]
    return {n: round(float(v), 3) for n, v in zip(names, vals)}


# ------------------------------------------------------------------ stage model

def train_stage_model(n_per_stage=180, extra=None, seed=42):
    """Train on synthetic scenes (+ optional real labelled (bgr, stage) pairs)."""
    X, y = [], []
    for si, st in enumerate(STAGES):
        for k in range(n_per_stage):
            X.append(image_features(draw_scene(st, seed=seed * 1000 + si * 10000 + k)))
            y.append(st)
    for bgr, st in (extra or []):
        X.append(image_features(bgr))
        y.append(st)
    X, y = np.array(X), np.array(y)
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.25, random_state=seed, stratify=y)
    clf = RandomForestClassifier(n_estimators=250, max_depth=None, min_samples_leaf=1, random_state=seed, n_jobs=-1)
    clf.fit(Xtr, ytr)
    acc = float(clf.score(Xte, yte))
    clf.fit(X, y)  # final model on all data
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump(clf, STAGE_MODEL)
    load_stage_model.cache_clear()
    return acc, len(y)


def _load_or_retrain(path, train, n_features):
    """Load a locally trained model; if it is missing or was saved by a different
    scikit-learn version (pickles are not portable), simply train it again here."""
    if path.exists():
        try:
            m = joblib.load(path)
            m.predict_proba(np.zeros((1, n_features), np.float32))
            return m
        except Exception:
            pass
    train()
    return joblib.load(path)


@lru_cache(maxsize=1)
def load_stage_model():
    m = _load_or_retrain(STAGE_MODEL, train_stage_model, len(image_features(np.zeros((64, 64, 3), np.uint8))))
    m.n_jobs = 1  # one photo at a time: thread start-up would cost more than the prediction
    return m


def predict_stage(bgr):
    clf = load_stage_model()
    p = clf.predict_proba(image_features(bgr).reshape(1, -1))[0]
    probs = {c: round(float(v), 3) for c, v in zip(clf.classes_, p)}
    best = max(probs, key=probs.get)
    return best, probs[best], probs


# ------------------------------------------------------------------ risk model

RISK_FEATURES = ["dist_ratio", "gap_h", "reuse_hamming", "blur", "brightness", "screen",
                 "stage_gap", "stage_conf", "gps_acc", "cluster_flag", "gallery"]


def _synthetic_risk_rows(n=6000, seed=7):
    """Simulated history of checks with officer labels (misleading=1). Replaced by real review logs in the pilot."""
    r = np.random.default_rng(seed)
    rows, labels = [], []
    for _ in range(n):
        bad = r.random() < 0.3
        kind = r.integers(0, 6) if bad else -1
        dist_ratio = r.uniform(0, 0.9) if kind != 0 else r.uniform(1.2, 30)
        gap = r.exponential(4) if kind != 1 else r.uniform(60, 800)
        ham = r.integers(14, 40) if kind != 2 else r.integers(0, 10)
        blur = r.uniform(80, 1500) if kind != 3 else r.uniform(0, 55)
        bright = r.uniform(70, 210) if kind != 3 else r.uniform(10, 200)
        screen = r.uniform(0, 0.15) if kind != 3 else r.uniform(0.0, 1.0)
        stage_gap = 0 if kind != 4 else r.integers(1, 4)
        if not bad and r.random() < 0.15:
            stage_gap = -r.integers(1, 3)  # under-reported: harmless
        stage_conf = r.uniform(0.4, 1.0)
        acc = r.uniform(3, 25) if r.random() > 0.1 else r.uniform(25, 60)
        cluster = 1 if (kind == 5 or (bad and r.random() < 0.3)) else int(r.random() < 0.05)
        gallery = 1 if (bad and r.random() < 0.25) else 0
        # label noise: officers sometimes overrule
        y = int(bad) if r.random() > 0.05 else int(not bad)
        rows.append([dist_ratio, gap, ham, blur, bright, screen, stage_gap, stage_conf, acc, cluster, gallery])
        labels.append(y)
    return np.array(rows, np.float32), np.array(labels)


def train_risk_model(extra_rows=None, seed=7):
    X, y = _synthetic_risk_rows(seed=seed)
    if extra_rows:
        ex = np.array([r[0] for r in extra_rows], np.float32)
        ey = np.array([r[1] for r in extra_rows])
        X, y = np.vstack([X, ex]), np.concatenate([y, ey])
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.25, random_state=seed, stratify=y)
    clf = RandomForestClassifier(n_estimators=200, max_depth=12, random_state=seed, n_jobs=-1, class_weight="balanced")
    clf.fit(Xtr, ytr)
    acc = float(clf.score(Xte, yte))
    clf.fit(X, y)
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump(clf, RISK_MODEL)
    load_risk_model.cache_clear()
    return acc, len(y)


@lru_cache(maxsize=1)
def load_risk_model():
    m = _load_or_retrain(RISK_MODEL, train_risk_model, len(RISK_FEATURES))
    m.n_jobs = 1
    return m


def predict_risk(feat: dict):
    clf = load_risk_model()
    x = np.array([[float(feat.get(k, 0) or 0) for k in RISK_FEATURES]], np.float32)
    return float(clf.predict_proba(x)[0][1])


def train_all():
    s_acc, s_n = train_stage_model()
    r_acc, r_n = train_risk_model()
    METRICS.write_text(json.dumps({"stage_accuracy_holdout": round(s_acc, 3), "stage_samples": s_n,
                                   "risk_accuracy_holdout": round(r_acc, 3), "risk_samples": r_n,
                                   "note": "Synthetic bootstrap. Retrain on officer-confirmed pilot photos."}, indent=2))
    return s_acc, r_acc


def model_metrics():
    try:
        return json.loads(METRICS.read_text())
    except Exception:
        return {}


# ------------------------------------------------------------------ K-Means: GPS patterns

def gps_pattern(points_xy, work_length_m, geofence_m, end_xy=None, current_xy=None):
    """points_xy: (x, y) metres of every photo of the work, in the work's local frame (start = 0,0).

    K-Means groups the photo positions; we then ask two questions a geo-tag alone cannot answer:
      * linear works (road / canal): how much of the sanctioned alignment do the clusters cover?
        All photos bunched at one end = the Jharkhand "one-corner" pattern.
      * any work: is there a photo far from every cluster of the work's other photos?
    """
    n = len(points_xy)
    if n < 4:
        return True, f"{n} photo point(s) — pattern check needs ≥ 4", {"clusters": []}
    P = np.array(points_xy, dtype=float)
    k = min(3, n - 1)
    km = KMeans(n_clusters=k, n_init=3, random_state=0).fit(P)
    labels, cents = km.labels_, km.cluster_centers_
    sizes = np.bincount(labels, minlength=k)
    clusters = [{"x": float(c[0]), "y": float(c[1]), "n": int(s)} for c, s in zip(cents, sizes)]
    spread = float(np.max(np.linalg.norm(P - P.mean(0), axis=1)))

    if end_xy is not None and work_length_m and work_length_m > 300:
        b = np.array(end_xy, dtype=float)
        t = np.clip(cents @ b / (b @ b), 0, 1)  # cluster centres projected onto the alignment
        coverage = float(t.max() - t.min())
        if coverage < 0.25:
            where = "start" if t.mean() < 0.33 else ("end" if t.mean() > 0.66 else "middle")
            return False, (f"All {n} photos in {k} K-Means clusters cover only {coverage:.0%} of the {work_length_m:,.0f} m "
                           f"alignment (bunched at the {where}) — rest of the work not shown"), {"clusters": clusters, "coverage": coverage}
        detail = f"{n} photos in {k} K-Means clusters cover {coverage:.0%} of the {work_length_m:,.0f} m alignment"
    else:
        detail = f"{n} photos in {k} K-Means clusters, spread {spread:,.0f} m — consistent with the work"

    for i, s in enumerate(sizes):
        if end_xy is None and s == 1 and n >= 5 and k > 1:  # point works only: spread along a road is expected
            d = float(np.min([np.linalg.norm(cents[i] - cents[j]) for j in range(k) if j != i]))
            # blame only the isolated photo itself, not its neighbours
            is_me = current_xy is None or float(np.linalg.norm(np.array(current_xy, float) - cents[i])) < 1.0
            if d > 3 * geofence_m and is_me:
                return False, f"This photo is {d:,.0f} m away from all other photos of this work", {"clusters": clusters}
    return True, detail, {"clusters": clusters}


# ------------------------------------------------------------------ YOLO (optional)

@lru_cache(maxsize=1)
def _yolo():
    try:
        from ultralytics import YOLO  # noqa
    except Exception:
        return None
    w = Path(settings.NN["YOLO_WEIGHTS"])
    if not w.exists():
        return None
    try:
        return YOLO(str(w))
    except Exception:
        return None


def yolo_detect(bgr, conf=0.35):
    """Returns (available, detections). Pretrained COCO classes (person, truck, car...) until site classes are fine-tuned."""
    m = _yolo()
    if m is None:
        return False, []
    res = m.predict(bgr, conf=conf, verbose=False)[0]
    out = []
    for b in res.boxes:
        x1, y1, x2, y2 = [float(v) for v in b.xyxy[0]]
        out.append({"label": res.names[int(b.cls)], "conf": round(float(b.conf), 2), "box": [x1, y1, x2, y2]})
    return True, out


def work_length_m(work):
    if work.end_lat is None:
        return 0.0
    from .checks import haversine_m
    return haversine_m(work.sanctioned_lat, work.sanctioned_lng, work.end_lat, work.end_lng)


def work_end_xy(work):
    if work.end_lat is None:
        return None
    from .checks import to_local_xy
    return to_local_xy(work.end_lat, work.end_lng, work.sanctioned_lat, work.sanctioned_lng)


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])
