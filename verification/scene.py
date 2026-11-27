"""Is this photo actually of a work site?  (relevance check)

The stage Random Forest always answers one of four stages — even for a photo of a printer.
So before the stage is judged, this check asks a more basic question: does the photo show a
construction / rural-works site at all?

How:
  * MobileNetV2 (ImageNet, ONNX, run with OpenCV DNN — no extra runtime) turns the photo into
    1,280 deep features and 1,000 object-class probabilities.
  * A logistic-regression head (`ml_models/site_head.npz`, trained by `manage.py train_site_model`)
    maps the deep features to P(site). It was trained on real construction-site photos and real
    everyday photos (homes, offices, people, animals, documents, products) — and tested on objects it
    never saw in training (printer, monitor, photocopier, laptop, keyboard, TV).
  * When a photo is rejected, the ImageNet labels explain what the photo looks like instead
    ("looks like: printer 0.81"), so the field staff and the officer understand why.
"""
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from django.conf import settings

MODEL_DIR = Path(settings.NN["MODEL_DIR"])
ONNX = MODEL_DIR / "mobilenetv2-feat.onnx"  # ONNX model-zoo MobileNetV2-12, pooled features exposed as a 2nd output
LABELS = MODEL_DIR / "imagenet_classes.txt"
HEAD = MODEL_DIR / "site_head.npz"   # plain NumPy arrays: works with any scikit-learn version
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


@lru_cache(maxsize=1)
def _net():
    if not ONNX.exists():
        return None
    return cv2.dnn.readNetFromONNX(str(ONNX))


@lru_cache(maxsize=1)
def labels():
    try:
        return [l.strip() for l in LABELS.read_text().splitlines()]
    except OSError:
        return []


@lru_cache(maxsize=1)
def _head():
    from .portable import load
    return load(HEAD) if HEAD.exists() else None


def available():
    return _net() is not None and _head() is not None


def embed(bgr):
    """Returns (features[1280], probs[1000]) or (None, None) if the model is not installed."""
    net = _net()
    if net is None:
        return None, None
    rgb = cv2.cvtColor(cv2.resize(bgr, (224, 224), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB).astype(np.float32) / 255
    x = ((rgb - MEAN) / STD).transpose(2, 0, 1)[None].astype(np.float32)
    net.setInput(x)
    outs = net.forward(net.getUnconnectedOutLayersNames())
    logits = next(o for o in outs if o.size == 1000)   # ImageNet class scores
    feat = next(o for o in outs if o.size == 1280)     # pooled deep features
    logits = logits.reshape(-1)
    p = np.exp(logits - logits.max())
    return feat.reshape(-1).astype(np.float32), p / p.sum()


def top_labels(probs, k=3):
    L = labels()
    idx = np.argsort(-probs)[:k]
    return [(L[i] if i < len(L) else str(i), round(float(probs[i]), 2)) for i in idx]


def head_features(feat):
    f = feat / (np.linalg.norm(feat) + 1e-6)  # L2-normalised embedding
    return f.reshape(1, -1)


def site_probability(bgr):
    """Returns (p_site or None, top ImageNet labels)."""
    feat, probs = embed(bgr)
    head = _head()
    if feat is None or head is None:
        return None, []
    p = float(head["model"].predict_proba(head_features(feat))[0][1])
    return p, top_labels(probs)


# Screens, computers, printers, phones, appliances, furniture: if the photo is mostly one of these
# (by ImageNet probability) and the site score is not clearly high, it is not evidence of a work.
DEVICE_CLASSES = {
    "printer", "photocopier", "monitor", "screen", "television", "desktop computer", "laptop", "notebook",
    "computer keyboard", "typewriter keyboard", "space bar", "mouse", "remote control", "cellular telephone", "iPod",
    "modem", "home theater", "projector", "web site", "CD player", "cassette player", "tape player", "radio",
    "microwave", "refrigerator", "dishwasher", "washer", "toaster", "espresso maker", "joystick", "hand-held computer",
    "calculator", "polaroid camera", "reflex camera", "studio couch", "four-poster", "quilt", "pillow", "wardrobe",
    "bookcase", "entertainment center", "toilet seat", "bathtub", "shower curtain"}
DEVICE_MASS = 0.60
DEVICE_SITE_OVERRIDE = 0.80


@lru_cache(maxsize=1)
def _device_idx():
    return np.array([i for i, l in enumerate(labels()) if l in DEVICE_CLASSES], dtype=int)


def decide(p_site, probs, min_p=None):
    """Shared rule for the pipeline and for training reports. Returns (ok, detail, extra)."""
    min_p = settings.NN["SITE_MIN_P"] if min_p is None else min_p
    top = top_labels(probs)
    idx = _device_idx()
    device = float(probs[idx].sum()) if idx.size else 0.0
    looks = ", ".join(f"{l} {v:.2f}" for l, v in top[:2])
    extra = {"p_site": p_site, "top": top, "device": round(device, 3)}
    if p_site < min_p:
        return False, f"Not a work-site photo (site score {p_site:.2f}) — looks like: {looks}", extra
    if device >= DEVICE_MASS and p_site < DEVICE_SITE_OVERRIDE:
        return False, f"Photo shows a device / indoor object, not the work — looks like: {looks}", extra
    return True, f"Work-site scene (site score {p_site:.2f})", extra


def check_site(bgr, min_p=None, embedding=None):
    """(ok, detail, extra). Fails when the photo is not of a work site (e.g. a printer, a room, a person, a document)."""
    feat, probs = embedding if embedding is not None else embed(bgr)
    head = _head()
    if feat is None or head is None:
        return True, "Scene model not installed — relevance not checked (run: python manage.py setup_models)", {"p_site": None, "top": []}
    p = float(head["model"].predict_proba(head_features(feat))[0][1])
    return decide(p, probs, min_p)
