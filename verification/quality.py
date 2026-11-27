"""Learned photo-quality checks: blur and photo-of-a-screen, plus daylight from GPS + time.

* Blur   — sharpness at several scales, the sharpest region of the photo (so a flat pond or sky isn't "blurry"),
           Crete-Roffet re-blur metric and direction of the blur (motion blur smears one way). A small classifier
           trained on real site photos vs. their motion / out-of-focus / soft versions decides.
* Screen — a phone photo of a laptop / monitor / phone screen showing a site picture: MobileNetV2 features plus
           the display's pixel-grid / moiré pattern and colour fringing. Trained on real site photos vs. the same
           photos re-photographed off a simulated display (with and without the laptop frame), plus real
           ImageNet photos of laptops, monitors, TVs and phones.
* Daylight — sun position computed from the photo's GPS and capture time: photos taken after sunset / before
           sunrise are flagged, even if the phone's night mode made them look bright.
"""
import math
from datetime import timezone as dt_tz
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from django.conf import settings

HEADS = Path(settings.NN["MODEL_DIR"]) / "quality_heads.npz"   # plain NumPy arrays: works with any scikit-learn version


# ------------------------------------------------------------------ features

def _gray640(bgr):
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    h, w = g.shape
    s = 640 / max(h, w)
    return cv2.resize(g, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else g


def blur_features(bgr):
    g = _gray640(bgr).astype(np.float32)
    lap = cv2.Laplacian(g, cv2.CV_32F)
    gx, gy = cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1)
    # sharpest regions: 8x8 grid of Laplacian variance → high percentiles
    h, w = g.shape
    blocks = [lap[y:y + h // 8, x:x + w // 8].var() for y in range(0, h - h // 8 + 1, h // 8) for x in range(0, w - w // 8 + 1, w // 8)]
    blocks = np.array(blocks) + 1e-3
    # Crete-Roffet: how much does extra blurring change the image? (sharp → a lot, blurry → little)
    def crete(axis):
        k = np.ones((1, 9), np.float32) / 9 if axis == 1 else np.ones((9, 1), np.float32) / 9
        b = cv2.filter2D(g, -1, k)
        d_f = np.abs(np.diff(g, axis=axis)); d_b = np.abs(np.diff(b, axis=axis))
        v = np.maximum(0, d_f - d_b)
        s_f, s_v = d_f.sum(), v.sum()
        return (s_f - s_v) / (s_f + 1e-6)
    cr = max(crete(0), crete(1))
    # direction: motion blur removes detail across one direction only
    energies = [np.mean((gx * math.cos(t) + gy * math.sin(t)) ** 2) for t in np.linspace(0, math.pi, 8, endpoint=False)]
    aniso = min(energies) / (max(energies) + 1e-6)
    # spectrum: share of energy at high frequencies
    f = np.abs(np.fft.fftshift(np.fft.fft2(g - g.mean())))
    yy, xx = np.ogrid[:h, :w]
    r = np.sqrt(((yy - h / 2) / (h / 2)) ** 2 + ((xx - w / 2) / (w / 2)) ** 2)
    hf = f[r > 0.35].sum() / (f.sum() + 1e-6)
    edges = cv2.Canny(g.astype(np.uint8), 50, 150).mean() / 255
    return np.array([math.log(lap.var() + 1e-3), math.log(np.mean(gx ** 2 + gy ** 2) + 1e-3),
                     math.log(np.percentile(blocks, 90)), math.log(np.percentile(blocks, 99)), math.log(np.median(blocks)),
                     cr, aniso, hf, edges, g.std() / 128], np.float32)


def screen_fft_features(bgr):
    g = _gray640(bgr).astype(np.float32)
    g = g[: g.shape[0] // 2 * 2, : g.shape[1] // 2 * 2]
    h, w = g.shape
    win = np.outer(np.hanning(h), np.hanning(w)).astype(np.float32)
    f = np.log1p(np.abs(np.fft.fftshift(np.fft.fft2((g - g.mean()) * win))))
    yy, xx = np.ogrid[:h, :w]
    r = np.sqrt(((yy - h / 2) / (h / 2)) ** 2 + ((xx - w / 2) / (w / 2)) ** 2)
    out = []
    for lo, hi in ((0.12, 0.3), (0.3, 0.55), (0.55, 0.85)):
        band = f[(r > lo) & (r < hi)]
        med = np.median(band)
        out += [float(np.percentile(band, 99.9) - med), float(np.percentile(band, 99) - med), float((band > med + 2.5).mean())]
    # colour fringing from R|G|B sub-pixels: high-frequency chroma relative to high-frequency luma
    s = 640 / max(bgr.shape[:2])
    c = cv2.resize(bgr, None, fx=min(1, s), fy=min(1, s), interpolation=cv2.INTER_AREA).astype(np.float32)
    hp = c - cv2.GaussianBlur(c, (0, 0), 1.2)
    luma = hp.mean(axis=2, keepdims=True)
    out.append(float(np.abs(hp - luma).mean() / (np.abs(luma).mean() + 1e-3)))
    return np.array(out, np.float32)


# ------------------------------------------------------------------ models

@lru_cache(maxsize=1)
def heads():
    from .portable import load
    return load(HEADS) if HEADS.exists() else None


def blur_probability(bgr):
    hd = heads()
    if not hd:
        return None
    return float(hd["blur"].predict_proba(blur_features(bgr).reshape(1, -1))[0][1])


def screen_probability(bgr, feat=None):
    hd = heads()
    if not hd:
        return None
    if feat is None:
        from . import scene
        feat, _ = scene.embed(bgr)
        if feat is None:
            return None
    from . import scene
    x = np.concatenate([scene.head_features(feat)[0], screen_fft_features(bgr) * hd.get("fft_scale", 1.0)]).reshape(1, -1)
    return float(hd["screen"].predict_proba(x)[0][1])


# ------------------------------------------------------------------ daylight from GPS + time

def sun_altitude(lat, lng, when_utc):
    """Solar elevation angle in degrees (NOAA approximation, accurate to well under a degree)."""
    t = when_utc.astimezone(dt_tz.utc)
    doy = t.timetuple().tm_yday
    hour = t.hour + t.minute / 60 + t.second / 3600
    g = 2 * math.pi / 365 * (doy - 1 + (hour - 12) / 24)
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    tst = hour * 60 + eqtime + 4 * lng                       # true solar time (minutes)
    ha = math.radians(tst / 4 - 180)
    la = math.radians(lat)
    cos_z = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    return 90 - math.degrees(math.acos(max(-1, min(1, cos_z))))


def check_daylight(lat, lng, captured_at, min_altitude=-4.0):
    """Fails when the sun was below the horizon (beyond early twilight) at the photo's place and time."""
    if lat is None or lng is None or captured_at is None:
        return True, "", {}
    alt = sun_altitude(lat, lng, captured_at)
    if alt < min_altitude:
        from django.utils import timezone
        local = timezone.localtime(captured_at)
        return False, f"Taken at night ({local:%H:%M}, sun {abs(alt):.0f}° below the horizon) — photograph the work in daylight", {"sun": alt}
    return True, f"Daylight (sun {alt:.0f}° above the horizon)" if alt >= 0 else f"Twilight (sun {abs(alt):.0f}° below the horizon)", {"sun": alt}
