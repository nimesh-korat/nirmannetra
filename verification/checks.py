"""Individual, explainable photo checks: location, time, reuse, quality.

Each check returns (ok: bool, detail: str, extra: dict). They are pure
functions so they can be unit-tested without a database.
"""
import hashlib
import math
from datetime import timedelta

import cv2
import imagehash
import numpy as np
from PIL import Image

EARTH_R = 6371000.0


# ------------------------------------------------------------------ geometry

def haversine_m(lat1, lng1, lat2, lng2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(math.sqrt(a))


def to_local_xy(lat, lng, lat0, lng0):
    """Equirectangular projection to metres around (lat0, lng0) — fine at site scale."""
    x = math.radians(lng - lng0) * EARTH_R * math.cos(math.radians(lat0))
    y = math.radians(lat - lat0) * EARTH_R
    return x, y


def distance_to_work_m(lat, lng, work):
    """Distance to sanctioned point, or to the sanctioned alignment for linear works (roads, canals)."""
    if work.end_lat is None or work.end_lng is None:
        return haversine_m(lat, lng, work.sanctioned_lat, work.sanctioned_lng), None
    px, py = to_local_xy(lat, lng, work.sanctioned_lat, work.sanctioned_lng)
    bx, by = to_local_xy(work.end_lat, work.end_lng, work.sanctioned_lat, work.sanctioned_lng)
    L2 = bx * bx + by * by
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, (px * bx + py * by) / L2))
    dx, dy = px - t * bx, py - t * by
    return math.hypot(dx, dy), t


def check_location(lat, lng, accuracy_m, work, max_accuracy_m=30):
    if lat is None or lng is None:
        return False, "No GPS fix attached to the photo", {"distance_m": None}
    if accuracy_m is not None and accuracy_m > max_accuracy_m:
        return False, f"GPS accuracy ±{accuracy_m:.0f} m is worse than ±{max_accuracy_m} m — re-capture with a better fix", {"distance_m": None}
    d, t = distance_to_work_m(lat, lng, work)
    fence = work.geofence_m
    where = "sanctioned alignment" if t is not None else "sanctioned point"
    acc = f" · GPS ±{accuracy_m:.0f} m" if accuracy_m is not None else ""
    if d <= fence:
        return True, f"{d:.0f} m from {where} (limit {fence} m){acc}", {"distance_m": d, "t": t}
    return False, f"{d:.0f} m from {where} — outside the {fence} m geo-fence{acc}", {"distance_m": d, "t": t}


# ------------------------------------------------------------------ time

def check_time(captured_at, uploaded_at, captured_in_app, window_hours=48, now=None, work_created=None):
    if not captured_in_app:
        return False, "Picked from gallery, not captured with the in-app camera", {}
    gap = uploaded_at - captured_at
    if gap < timedelta(minutes=-5):
        return False, "Capture time is after upload time — device clock tampered?", {"gap_h": gap.total_seconds() / 3600}
    if now is not None and captured_at > now + timedelta(minutes=5):
        return False, "Capture time is in the future", {"gap_h": 0}
    if work_created is not None and captured_at < work_created - timedelta(days=1):
        return False, "Photo is older than the work's registration — an old photo", {"gap_h": gap.total_seconds() / 3600}
    hours = gap.total_seconds() / 3600
    if hours > window_hours:
        days = hours / 24
        return False, f"Uploaded {days:.1f} days after capture (visit window {window_hours} h)", {"gap_h": hours}
    if hours > 1:
        return True, f"Captured in app, synced {hours:.1f} h later (offline queue) — within window", {"gap_h": hours}
    return True, "Captured in app, uploaded within the visit window", {"gap_h": hours}


# ------------------------------------------------------------------ hashing / reuse

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def phash_of(bgr) -> str:
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    return str(imagehash.phash(Image.fromarray(rgb), hash_size=16))  # 256-bit


def hamming(h1: str, h2: str) -> int:
    """Bit distance between two hex perceptual hashes (fast: integer XOR + popcount)."""
    return (int(h1, 16) ^ int(h2, 16)).bit_count()


def orb_similarity(bgr1, bgr2):
    """ORB key-points + RANSAC similarity transform + ECC refinement, then correlation of the aligned images.

    Returns (inlier_ratio, aligned_ncc). A cropped / resized / re-exposed copy of the
    same photo aligns almost perfectly (NCC > 0.85); two different photos of similar
    scenes may share key-points but do not survive alignment.
    """
    a = cv2.resize(bgr1, (480, 360))
    b = cv2.resize(bgr2, (480, 360))
    g1, g2 = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY), cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    orb = cv2.ORB_create(1000)
    k1, d1 = orb.detectAndCompute(g1, None)
    k2, d2 = orb.detectAndCompute(g2, None)
    if d1 is None or d2 is None or len(k1) < 10 or len(k2) < 10:
        return 0.0, 0.0
    matches = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d1, d2, k=2)
    good = [m for m, *n in matches if n and m.distance < 0.75 * n[0].distance]
    if len(good) < 12:
        return len(good) / max(len(k1), 1), 0.0
    src = np.float32([k1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst = np.float32([k2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    # Re-shoots / crops / resizes are close to a similarity transform (4 DoF) — robust even on low-texture scenes
    M, mask = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=4.0)
    inliers = int(mask.sum()) if mask is not None else 0
    ratio = inliers / max(min(len(k1), len(k2)), 1)
    if M is None or inliers < 10:
        return ratio, 0.0
    scale = float(np.hypot(M[0, 0], M[1, 0]))
    angle = float(np.degrees(np.arctan2(M[1, 0], M[0, 0])))
    if not (0.6 < scale < 1.6) or abs(angle) > 20:
        return ratio, 0.0
    # correlate band-passed detail: flat sky / soil would make any two site photos look alike
    hp = lambda g: cv2.GaussianBlur(g, (0, 0), 1.5).astype(np.float32) - cv2.GaussianBlur(g, (0, 0), 6).astype(np.float32)
    h2 = hp(g2)

    h1 = hp(g1)

    def aligned_ncc(warp):
        """warp maps g1 -> g2. Always resample in the enlarging direction (shrinking aliases fine detail)."""
        sc = float(np.hypot(warp[0, 0], warp[1, 0]))
        src, ref, w = (g1, h2, warp) if sc >= 1 else (g2, h1, cv2.invertAffineTransform(warp))
        warped = cv2.warpAffine(src, w, (480, 360))
        valid = cv2.warpAffine(np.ones_like(src) * 255, w, (480, 360)) > 0
        if valid.mean() < 0.5:
            return 0.0
        valid = cv2.erode(valid.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
        x = hp(warped)[valid]; y = ref[valid]
        x = x - x.mean(); y = y - y.mean()
        return float((x * y).sum() / (np.sqrt((x * x).sum() * (y * y).sum()) + 1e-6))

    best = aligned_ncc(M)
    if best >= 0.97 or best < 0.45:  # clearly the same photo / clearly different: skip the slow refinement
        return ratio, best
    # borderline: refine with ECC (intensity-based); keep it only if it improves the match
    try:
        f1 = cv2.GaussianBlur(g1, (0, 0), 1.0).astype(np.float32) / 255
        f2 = cv2.GaussianBlur(g2, (0, 0), 1.0).astype(np.float32) / 255
        inv = cv2.invertAffineTransform(M.astype(np.float32))  # ECC estimates template(g2) -> input(g1)
        _, inv = cv2.findTransformECC(f2, f1, inv, cv2.MOTION_AFFINE,
                                      (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-5), None, 3)
        best = max(best, aligned_ncc(cv2.invertAffineTransform(inv)))
    except cv2.error:
        pass
    return ratio, best


def check_reuse(sha, phash, candidates, bgr=None, load_bgr=None, window=100, top=5, ncc_min=0.95):
    """Find an exact or near-duplicate earlier photo anywhere in the district.

    1. identical SHA-256                      -> exact copy (byte-for-byte re-upload)
    2. 256-bit perceptual hash shortlists the `top` closest earlier photos (distance <= window)
    3. each is confirmed by OpenCV: ORB key-points -> similarity transform -> ECC refinement ->
       band-passed correlation (NCC >= ncc_min). Cropped / resized / re-exposed copies score ~0.99;
       different photos of similar-looking sites stay well below.
    candidates: iterable of (photo_obj, sha, phash, label).
    """
    near = []
    for obj, c_sha, c_phash, label in candidates:
        if c_sha and c_sha == sha:
            return False, f"Exact copy of a photo already uploaded for {label}", {"reuse_of": obj, "hamming": 0, "orb": 1.0}
        if c_phash and len(c_phash) == len(phash):
            d = hamming(phash, c_phash)
            if d <= window:
                near.append((d, obj, label))
    near.sort(key=lambda x: x[0])
    for d, obj, label in near[:top]:
        if bgr is None or load_bgr is None:
            break
        try:
            _, ncc = orb_similarity(bgr, load_bgr(obj))
        except Exception:
            continue
        if ncc >= ncc_min:
            return False, (f"Near-duplicate of a photo for {label} (pHash distance {d}/256, "
                           f"OpenCV aligned match {ncc:.2f})"), {"reuse_of": obj, "hamming": d, "orb": ncc}
    return True, "No earlier photo matches (SHA-256, perceptual hash, ORB/ECC alignment)", {}


# ------------------------------------------------------------------ quality

def blur_score(gray):
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def screen_score(gray):
    """Detect a photo of a screen (phone/monitor shown to the camera).

    Cues: a dark, uniform bezel framing a much brighter centre, plus sharp
    periodic peaks in the FFT from the pixel grid (moire). Returns 0..1.
    """
    h, w = gray.shape
    b = max(8, int(min(h, w) * 0.05))
    border = np.concatenate([gray[:b].ravel(), gray[-b:].ravel(), gray[:, :b].ravel(), gray[:, -b:].ravel()])
    center = gray[h // 4: 3 * h // 4, w // 4: 3 * w // 4]
    dark_frac = float((border < 40).mean())
    contrast = float(np.clip((center.mean() - border.mean()) / 80.0, 0, 1))
    bezel = dark_frac * contrast
    if bezel < 0.05:
        return round(bezel, 3)
    g = cv2.resize(gray, (512, 512)).astype(np.float32)
    g -= g.mean()
    f = np.log1p(np.abs(np.fft.fftshift(np.fft.fft2(g))))
    yy, xx = np.ogrid[:512, :512]
    r = np.sqrt((yy - 256) ** 2 + (xx - 256) ** 2)
    band = f[(r > 120) & (r < 250)]
    peak = float(np.percentile(band, 99.95) - np.median(band))
    moire = float(np.clip((peak - 2.5) / 2.5, 0, 1))
    return round(bezel * (0.5 + 0.5 * moire), 3)


def check_quality(bgr, blur_min=40.0, dark_min=45.0, screen_max=0.35, feat=None):
    """Blur, darkness and photo-of-a-screen. Uses the trained detectors (verification/quality.py) when installed,
    with simple rules as a safety net."""
    from . import quality
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray, (640, int(640 * gray.shape[0] / gray.shape[1])))
    blur = blur_score(small)
    bright = float(small.mean())
    p75 = float(np.percentile(small, 75))
    scr = screen_score(gray)                       # dark bezel + moiré rule
    hd = quality.heads()
    blur_p = quality.blur_probability(bgr) if hd else None
    screen_p = quality.screen_probability(bgr, feat) if hd else None
    problems = []
    too_dark = bright < dark_min or p75 < 60
    if too_dark:  # a near-black photo can't be judged for blur or screens — just ask for a daylight photo
        return False, f"Poor quality: too dark (brightness {bright:.0f}) — take it again in daylight", {
            "blur": blur, "brightness": bright, "screen": 0.0, "blur_p": None, "screen_p": None}
    if (blur_p is not None and blur_p >= hd["blur_threshold"]) or blur < 15:
        problems.append("blurry — hold the phone steady and tap to focus" + (f" (blur {blur_p:.2f})" if blur_p is not None else f" (sharpness {blur:.0f})"))
    elif blur_p is None and blur < blur_min:
        problems.append(f"blurry (sharpness {blur:.0f} < {blur_min:.0f})")
    if scr > screen_max or (screen_p is not None and screen_p >= hd["screen_threshold"]):
        problems.append("looks like a photo of a laptop / phone / monitor screen" + (f" ({max(scr, screen_p or 0):.2f})"))
    extra = {"blur": blur, "brightness": bright, "screen": max(scr, screen_p or 0), "blur_p": blur_p, "screen_p": screen_p}
    if problems:
        return False, "Poor quality: " + "; ".join(problems), extra
    return True, f"Sharp, well lit ({bright:.0f}), not a photo of a screen", extra
