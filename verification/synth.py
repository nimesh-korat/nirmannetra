"""Synthetic site-photo generator.

The PS starts with few labelled stage photos (see the risk table in the
synopsis). To have a working Random Forest from day 1, we bootstrap it on
procedurally drawn scenes of the four stages named in the PS. During the pilot
the model is retrained on real, officer-confirmed photos
(`python manage.py train_models --from-db`).

Also used to make "planted error" photos for testing: blurry, dark, photo of a
screen, near-duplicate.
"""
import numpy as np
import cv2

STAGES = ["excavation", "foundation", "concrete", "completed"]


def _rng(seed):
    return np.random.default_rng(seed)


def _jitter(c, r, amt=18):
    return tuple(int(np.clip(v + r.integers(-amt, amt + 1), 0, 255)) for v in c)


def _background(r, w, h):
    img = np.zeros((h, w, 3), np.uint8)
    horizon = int(h * r.uniform(0.32, 0.45))
    top, bot = _jitter((235, 200, 150), r), _jitter((250, 230, 205), r)  # BGR sky
    for y in range(horizon):
        t = y / max(horizon - 1, 1)
        img[y, :] = [int(top[i] * (1 - t) + bot[i] * t) for i in range(3)]
    ground = _jitter((95, 145, 185), r, 20)  # dry soil (BGR)
    img[horizon:, :] = ground
    # soil texture
    noise = r.normal(0, 10, (h - horizon, w, 1)).astype(np.int16)
    img[horizon:] = np.clip(img[horizon:].astype(np.int16) + noise, 0, 255).astype(np.uint8)
    # a few trees on the horizon
    for _ in range(r.integers(1, 4)):
        x = int(r.uniform(0, w))
        cv2.line(img, (x, horizon), (x, horizon - int(h * 0.06)), (40, 60, 90), 3)
        cv2.circle(img, (x, horizon - int(h * 0.09)), int(h * r.uniform(0.04, 0.07)), _jitter((60, 130, 70), r), -1)
    return img, horizon


def _pit(img, r, horizon, depth_frac):
    h, w = img.shape[:2]
    cx = int(w * r.uniform(0.42, 0.58))
    top_w = int(w * r.uniform(0.55, 0.75))
    y0 = int(horizon + (h - horizon) * r.uniform(0.18, 0.3))
    y1 = int(y0 + (h - y0) * depth_frac)
    bot_w = int(top_w * r.uniform(0.55, 0.75))
    pts = np.array([[cx - top_w // 2, y0], [cx + top_w // 2, y0], [cx + bot_w // 2, y1], [cx - bot_w // 2, y1]])
    cv2.fillPoly(img, [pts], _jitter((55, 85, 120), r, 12))
    # inner wall shading
    cv2.fillPoly(img, [np.array([pts[0], pts[3], [pts[3][0] + 12, pts[3][1]], [pts[0][0] + 18, pts[0][1]]])], (45, 70, 100))
    return pts, (cx, y0, y1, top_w, bot_w)


def _mound(img, r, horizon):
    h, w = img.shape[:2]
    x = int(w * r.choice([0.12, 0.88]))
    y = int(horizon + (h - horizon) * 0.25)
    cv2.ellipse(img, (x, y), (int(w * 0.12), int(h * 0.07)), 0, 180, 360, _jitter((70, 110, 150), r), -1)


def draw_scene(stage, seed=0, size=(640, 480)):
    """Return a BGR image of a rural work at the given stage."""
    r = _rng(seed)
    w, h = size
    img, horizon = _background(r, w, h)

    if stage == "excavation":
        _pit(img, r, horizon, r.uniform(0.45, 0.7))
        _mound(img, r, horizon)
        if r.random() < 0.6:  # spade / pickaxe marks
            for _ in range(int(r.integers(3, 8))):
                x, y = int(r.uniform(0, w)), int(r.uniform(horizon + 10, h))
                cv2.line(img, (x, y), (x + int(r.integers(5, 20)), y + 2), (50, 80, 110), 2)

    elif stage == "foundation":
        pts, (cx, y0, y1, tw, bw) = _pit(img, r, horizon, r.uniform(0.35, 0.55))
        # brick / stone courses at the bottom of the trench
        course_h = max(6, int((y1 - y0) * 0.14))
        brick = _jitter((60, 80, 170), r, 15)
        for k in range(int(r.integers(2, 4))):
            yy = y1 - (k + 1) * course_h
            half = int(bw / 2 + (tw - bw) / 2 * (y1 - yy) / max(y1 - y0, 1)) - 6
            cv2.rectangle(img, (cx - half, yy), (cx + half, yy + course_h - 1), brick, -1)
            for x in range(cx - half + (k % 2) * 12, cx + half, 24):
                cv2.line(img, (x, yy), (x, yy + course_h - 1), (180, 190, 195), 1)
            cv2.line(img, (cx - half, yy), (cx + half, yy), (180, 190, 195), 1)
        # rebar starters
        for x in range(cx - bw // 2 + 10, cx + bw // 2 - 5, int(r.integers(22, 36))):
            cv2.line(img, (x, y1 - 3 * course_h), (x, y0 - int(h * 0.08)), (40, 50, 80), 2)

    elif stage == "concrete":
        slab_y = int(horizon + (h - horizon) * r.uniform(0.2, 0.35))
        x0, x1 = int(w * r.uniform(0.1, 0.2)), int(w * r.uniform(0.8, 0.9))
        grey = _jitter((165, 168, 170), r, 12)
        cv2.rectangle(img, (x0, slab_y), (x1, slab_y + int(h * 0.12)), grey, -1)
        # columns with rebar
        n_cols = int(r.integers(3, 6))
        for i in range(n_cols):
            x = int(x0 + (x1 - x0) * (i + 0.5) / n_cols)
            top = slab_y - int(h * r.uniform(0.18, 0.28))
            cv2.rectangle(img, (x - 10, top), (x + 10, slab_y), _jitter((150, 155, 158), r, 8), -1)
            for dx in (-6, 0, 6):
                cv2.line(img, (x + dx, top - int(h * 0.05)), (x + dx, top), (45, 55, 85), 2)
        # wet concrete sheen + formwork planks
        cv2.rectangle(img, (x0, slab_y), (x1, slab_y + 6), (200, 202, 205), -1)
        for x in range(x0, x1, 40):
            cv2.rectangle(img, (x, slab_y + int(h * 0.12)), (x + 30, slab_y + int(h * 0.15)), (60, 120, 170), -1)
        if r.random() < 0.5:  # mixer
            mx = int(w * r.choice([0.08, 0.92]))
            cv2.circle(img, (mx, h - int(h * 0.15)), int(h * 0.07), (40, 170, 230), -1)

    elif stage == "completed":
        by = int(horizon + (h - horizon) * r.uniform(0.35, 0.55))
        x0, x1 = int(w * r.uniform(0.18, 0.3)), int(w * r.uniform(0.7, 0.82))
        top = by - int(h * r.uniform(0.25, 0.35))
        wall = _jitter(r.choice([(200, 225, 240), (170, 210, 235), (210, 200, 230), (220, 220, 215)]), r, 10)
        cv2.rectangle(img, (x0, top), (x1, by), wall, -1)
        roof = _jitter((60, 70, 150), r, 15)
        cv2.fillPoly(img, [np.array([[x0 - 15, top], [x1 + 15, top], [(x0 + x1) // 2, top - int(h * 0.12)]])], roof)
        dx = (x0 + x1) // 2
        cv2.rectangle(img, (dx - 18, by - int(h * 0.13)), (dx + 18, by), (40, 70, 110), -1)
        for wx in (x0 + (dx - x0) // 2, dx + (x1 - dx) // 2):
            cv2.rectangle(img, (wx - 16, top + 25), (wx + 16, top + 55), (120, 90, 60), -1)
            cv2.line(img, (wx, top + 25), (wx, top + 55), (230, 230, 230), 2)
        # plinth + paved approach
        cv2.rectangle(img, (x0 - 8, by), (x1 + 8, by + 10), (150, 150, 150), -1)
        cv2.fillPoly(img, [np.array([[dx - 20, by + 10], [dx + 20, by + 10], [dx + 60, h], [dx - 60, h]])], (175, 175, 172))
        if r.random() < 0.5:
            cv2.rectangle(img, (x1 + 25, by - 40), (x1 + 75, by - 10), (240, 240, 240), -1)  # name board
            cv2.putText(img, "WORK", (x1 + 28, by - 20), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (30, 30, 30), 1)
    else:
        raise ValueError(stage)

    # camera variation: brightness, slight blur, noise
    alpha, beta = r.uniform(0.85, 1.15), r.uniform(-15, 15)
    img = cv2.convertScaleAbs(img, alpha=alpha, beta=beta)
    if r.random() < 0.3:
        img = cv2.GaussianBlur(img, (3, 3), 0)
    noise = r.normal(0, 4, img.shape).astype(np.int16)
    img = np.clip(img.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    return img


# ---------- planted errors for testing the checks ----------

def make_blurry(img):
    return cv2.GaussianBlur(img, (31, 31), 12)


def make_dark(img):
    return cv2.convertScaleAbs(img, alpha=0.18, beta=0)


def make_screen_photo(img, seed=0):
    """Simulate photographing another phone/monitor: bezel, pixel grid (moire), glare."""
    r = _rng(seed)
    h, w = img.shape[:2]
    inner = cv2.resize(img, (int(w * 0.8), int(h * 0.78)))
    # RGB sub-pixel grid
    grid = np.ones_like(inner, dtype=np.float32)
    grid[:, ::3, :] *= 0.55
    grid[::3, :, :] *= 0.65
    inner = np.clip(inner.astype(np.float32) * grid, 0, 255).astype(np.uint8)
    out = np.full_like(img, 18)
    y0, x0 = (h - inner.shape[0]) // 2, (w - inner.shape[1]) // 2
    out[y0:y0 + inner.shape[0], x0:x0 + inner.shape[1]] = inner
    # glare
    overlay = out.copy()
    cv2.ellipse(overlay, (int(w * r.uniform(0.3, 0.7)), int(h * 0.3)), (int(w * 0.25), int(h * 0.1)), -20, 0, 360, (255, 255, 255), -1)
    out = cv2.addWeighted(overlay, 0.18, out, 0.82, 0)
    return out


def make_near_duplicate(img, seed=0):
    """Slight crop + resize + brightness change: what people do to dodge exact-hash checks."""
    r = _rng(seed)
    h, w = img.shape[:2]
    c = int(min(h, w) * r.uniform(0.02, 0.05))
    crop = img[c:h - c, c:w - c]
    crop = cv2.resize(crop, (w, h))
    return cv2.convertScaleAbs(crop, alpha=r.uniform(0.95, 1.05), beta=r.uniform(-6, 6))
