"""Verification pipeline — runs for every photo upload.

Location (to the step's target point) → Time → Reuse → Quality → Is it a site? → Stage (RF [+YOLO]) →
K-Means pattern → Risk RF → one confidence score with reasons, per photo. finalize_submission() then
summarises the 3-photo set for the officer.

The AI only recommends; the officer decides (OfficerAction).
"""
import cv2
import numpy as np
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core.models import STAGE_ORDER, AuditLog, Photo, Stage, Submission, Verification, Work, stage_index
from core.sequence import POS_LABEL, target_point

from . import checks, ml, quality, scene

CFG = settings.NN

# Penalty weights for the explainable rule score (product of (1 - penalty) over failed checks)
PENALTY = {"location": 0.45, "time": 0.30, "reuse": 0.55, "quality": 0.30, "scene": 0.60, "stage": 0.50, "pattern": 0.20}
# A photo is VERIFIED only when BOTH the location evidence (GPS, time, pattern) AND the image evidence
# (real site photo, right stage, not reused, usable quality) agree. Any failed check sends it to the officer;
# the confidence score only ranks flagged works by risk.

GU = {
    "location": "ફોટો કામના સ્થળથી દૂર લેવાયો છે",
    "time": "ફોટો જૂનો છે અથવા સમય મેળ ખાતો નથી",
    "reuse": "આ ફોટો પહેલાં બીજા કામ માટે અપલોડ થયેલો છે",
    "quality": "ફોટો ઝાંખો / અંધારો / સ્ક્રીનનો ફોટો છે",
    "stage": "જાહેર કરેલ તબક્કો ફોટામાં દેખાતા તબક્કા સાથે મેળ ખાતો નથી",
    "scene": "ફોટામાં કામનું સ્થળ દેખાતું નથી",
    "pattern": "બધા ફોટા કામના એક જ ખૂણેથી લેવાયા છે",
}
STAGE_GU = {"excavation": "ખોદકામ", "foundation": "પાયો", "concrete": "કોંક્રિટ", "completed": "પૂર્ણ"}


def read_bgr(photo: Photo):
    data = np.frombuffer(photo.image.open("rb").read(), np.uint8)
    photo.image.close()
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Could not decode image")
    return img


_small_cache = {}


def read_small(photo: Photo):
    """Photo resized to max 640 px, cached (64 most recent) — enough for the ORB/ECC duplicate check."""
    key = (photo.pk, photo.image.name)
    if key in _small_cache:
        return _small_cache[key]
    img = read_bgr(photo)
    h, w = img.shape[:2]
    s = min(1.0, 640 / max(h, w))
    if s < 1:
        img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    if len(_small_cache) >= 64:
        _small_cache.pop(next(iter(_small_cache)))
    _small_cache[key] = img
    return img


def fingerprint(photo: Photo, bgr=None):
    data = photo.image.open("rb").read()
    photo.image.close()
    bgr = bgr if bgr is not None else cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    photo.sha256 = checks.sha256_bytes(data)
    photo.phash = checks.phash_of(bgr)
    photo.save(update_fields=["sha256", "phash"])
    return bgr


def check_step_location(photo, work):
    """Distance to where THIS step's photo must be taken (start / middle / end point of a road, or the site point)."""
    max_acc = CFG["GPS_ACCURACY_MAX_M"]
    if photo.lat is None or photo.lng is None:
        return False, "No GPS fix attached to the photo", {"distance_m": None}
    if photo.gps_accuracy_m is not None and photo.gps_accuracy_m > max_acc:
        return False, f"GPS accuracy ±{photo.gps_accuracy_m:.0f} m is worse than ±{max_acc} m — re-take with a better fix", {"distance_m": None}
    tlat, tlng, kind = target_point(work, photo.angle)
    acc = f" · GPS ±{photo.gps_accuracy_m:.0f} m" if photo.gps_accuracy_m is not None else ""
    if kind == "alignment":  # close-up on a road: anywhere on the alignment
        d, _ = checks.distance_to_work_m(photo.lat, photo.lng, work)
        where = "the road / canal alignment"
    else:
        d = checks.haversine_m(photo.lat, photo.lng, tlat, tlng)
        where = f"the {POS_LABEL[photo.angle][0].upper()} point" if work.is_linear and photo.angle in POS_LABEL else "the site point"
    fence = work.geofence_m
    if d <= fence:
        return True, f"{d:.0f} m from {where} (limit {fence} m){acc}", {"distance_m": d}
    return False, f"{d:,.0f} m from {where} — outside the {fence} m limit{acc}", {"distance_m": d}


@transaction.atomic
def verify_photo(photo: Photo, request=None) -> Verification:
    work = photo.work
    bgr = read_bgr(photo)
    if not photo.phash or not photo.sha256:
        fingerprint(photo, bgr)

    reasons, reasons_gu, failed = [], [], set()

    # 1. Location
    loc_ok, loc_d, loc_x = check_step_location(photo, work)
    # 2. Time
    t_ok, t_d, t_x = checks.check_time(photo.captured_at, photo.uploaded_at, photo.captured_in_app,
                                        CFG["VISIT_WINDOW_HOURS"], now=timezone.now(), work_created=work.created_at)
    if t_ok and CFG.get("DAYLIGHT_ONLY", True):
        d_ok, d_d, d_x = quality.check_daylight(photo.lat, photo.lng, photo.captured_at)
        if not d_ok:
            t_ok, t_d = False, d_d
            t_x = {**t_x, **d_x, "night": True}
    # 3. Reuse (against every other photo in the district)
    # shortlist on hashes only (cheap), then load just the closest photos for OpenCV alignment
    rows = (Photo.objects.exclude(pk=photo.pk).exclude(phash="").filter(uploaded_at__lte=photo.uploaded_at)
            .values_list("pk", "sha256", "phash"))
    exact = [pk for pk, sha, _ in rows if sha and sha == photo.sha256]
    near = sorted(((checks.hamming(photo.phash, ph), pk) for pk, _, ph in rows if len(ph) == len(photo.phash)))[:5]
    ids = exact[:1] + [pk for d, pk in near if d <= CFG["REUSE_PHASH_WINDOW"]]
    objs = {p.pk: p for p in Photo.objects.filter(pk__in=ids).select_related("work__village")}

    def _label(p):
        if p.work_id == work.id and p.submission_id == photo.submission_id:
            return f"side {p.side} of this same set"
        return f"{p.work.work_id} ({p.work.village.name}, {p.captured_at:%d %b %Y})"
    cands = [(objs[i], objs[i].sha256, objs[i].phash, _label(objs[i])) for i in ids if i in objs]
    r_ok, r_d, r_x = checks.check_reuse(photo.sha256, photo.phash, cands, bgr=bgr, load_bgr=read_small,
                                        window=CFG["REUSE_PHASH_WINDOW"], ncc_min=CFG["REUSE_NCC_MIN"])
    # 4. Quality
    emb = scene.embed(bgr)  # MobileNetV2 once per photo: shared by the screen, site and stage checks
    q_ok, q_d, q_x = checks.check_quality(bgr, CFG["BLUR_MIN"], CFG["DARK_MIN"], CFG["SCREEN_MOIRE_MAX"], feat=emb[0])
    # 5. Is it a work-site photo at all? (MobileNetV2 deep features + trained head). A printer at the right GPS is not evidence.
    if q_ok:
        sc_ok, sc_d, sc_x = scene.check_site(bgr, embedding=emb if emb[0] is not None else None)
    else:
        sc_ok, sc_d, sc_x = True, "Not judged — photo quality too poor", {"p_site": None, "top": []}
    # 6. Stage (Random Forest) + YOLO objects
    ai_stage, s_conf, s_probs = ml.predict_stage(bgr)
    yolo_on, dets = ml.yolo_detect(bgr)
    if not yolo_on:
        dets = [{"label": l, "conf": p} for l, p in sc_x.get("top", [])]  # what the photo looks like (ImageNet)
    gap = stage_index(photo.reported_stage) - stage_index(ai_stage)
    st_ok = not (gap > 0 and s_conf >= 0.45)
    if not q_ok or not sc_ok:
        st_ok = True  # don't judge the stage of an unusable or non-site photo; that check already fails
    # 6. K-Means GPS pattern over all of this work's photos
    live = list(work.photos.exclude(lat=None).filter(superseded=False))
    pts = [checks.to_local_xy(p.lat, p.lng, work.sanctioned_lat, work.sanctioned_lng) for p in live]
    if work.is_linear and len({p.angle for p in live} & {"start", "middle", "end"}) < 3:
        c_ok, c_d = True, f"{len(pts)} photo points — alignment coverage is checked once start, middle and end sets exist"
    else:
        me = checks.to_local_xy(photo.lat, photo.lng, work.sanctioned_lat, work.sanctioned_lng) if photo.lat is not None else None
        c_ok, c_d, _ = ml.gps_pattern(pts, ml.work_length_m(work), work.geofence_m, ml.work_end_xy(work), current_xy=me)

    for name, ok, detail in [("location", loc_ok, loc_d), ("time", t_ok, t_d), ("reuse", r_ok, r_d), ("quality", q_ok, q_d), ("scene", sc_ok, sc_d),
                             ("stage", st_ok, f"Reported {photo.get_reported_stage_display()}, photo shows "
                                              f"{Stage(ai_stage).label} ({s_conf:.2f})"),
                             ("pattern", c_ok, c_d)]:
        if not ok:
            failed.add(name)
            reasons.append(detail)
            g = GU[name]
            if name == "stage":
                g = f"જાહેર: {STAGE_GU[photo.reported_stage]}, ફોટામાં: {STAGE_GU[ai_stage]}"
            if name == "time" and t_x.get("night"):
                g = "ફોટો રાત્રે લેવાયો છે — દિવસના પ્રકાશમાં ફોટો લો"
            if name == "quality" and "screen" in detail:
                g = "આ લેપટોપ/મોબાઇલ/સ્ક્રીનનો ફોટો લાગે છે — કામનો સીધો ફોટો લો"
            elif name == "quality" and "blurry" in detail:
                g = "ફોટો ઝાંખો છે — ફોન સ્થિર રાખી, ફોકસ કરીને ફરી લો"
            elif name == "quality" and "dark" in detail:
                g = "ફોટો ખૂબ અંધારો છે — દિવસના પ્રકાશમાં ફરી લો"
            if name == "scene" and sc_x.get("top"):
                g = f"ફોટામાં કામનું સ્થળ દેખાતું નથી — તે '{sc_x['top'][0][0]}' જેવો લાગે છે"
            reasons_gu.append(g)

    # Rule score (explainable) — stage penalty scaled by how sure the model is
    rule = 1.0
    for name in failed:
        pen = PENALTY[name] * (s_conf if name == "stage" else 1.0)
        rule *= (1 - pen)

    # Risk Random Forest over the same signals
    dist_ratio = (loc_x.get("distance_m") or 0) / max(work.geofence_m, 1) if loc_x.get("distance_m") is not None else (5.0 if not loc_ok else 0)
    risk = ml.predict_risk({
        "dist_ratio": dist_ratio, "gap_h": t_x.get("gap_h", 0), "reuse_hamming": 2 if not r_ok else 40,
        "blur": q_x["blur"], "brightness": q_x["brightness"], "screen": q_x["screen"],
        "stage_gap": gap, "stage_conf": s_conf, "gps_acc": photo.gps_accuracy_m or 10,
        "cluster_flag": 0 if c_ok else 1, "gallery": 0 if photo.captured_in_app else 1,
    })
    confidence = round(0.7 * rule + 0.3 * (1 - risk), 3)
    flagged = bool(failed) or confidence < CFG["FLAG_SCORE_BELOW"]

    v, _ = Verification.objects.update_or_create(photo=photo, defaults=dict(
        location_ok=loc_ok, location_detail=loc_d, distance_m=loc_x.get("distance_m"),
        time_ok=t_ok, time_detail=t_d,
        reuse_ok=r_ok, reuse_detail=r_d, reuse_of=r_x.get("reuse_of"),
        quality_ok=q_ok, quality_detail=q_d,
        scene_ok=sc_ok, scene_detail=sc_d, site_score=sc_x.get("p_site"), scene_labels=sc_x.get("top", []), blur=q_x["blur"], brightness=q_x["brightness"], screen_score=q_x["screen"],
        stage_ok=st_ok, ai_stage=ai_stage, stage_confidence=s_conf, stage_probs=s_probs, detections=dets,
        cluster_ok=c_ok, cluster_detail=c_d,
        risk_probability=round(risk, 3), confidence=confidence,
        decision=Verification.Decision.FLAGGED if flagged else Verification.Decision.PASS,
        reasons=reasons, reasons_gu=reasons_gu,
    ))

    AuditLog.log("verified", work=work, request=request,
                 detail=f"photo {photo.pk} (side {photo.side}): confidence {confidence:.2f} · {'FLAGGED' if flagged else 'pass'}"
                        + (f" · {'; '.join(reasons)}" if reasons else ""))
    return v


def finalize_submission(sub: Submission):
    """After a set's photos are verified: summarise for the officer and update the work's status."""
    photos = list(sub.current_photos())
    vs = [p.verification for p in photos if hasattr(p, "verification")]
    sub.ai_flagged = any(v.decision == Verification.Decision.FLAGGED for v in vs)
    sub.ai_confidence = min((v.confidence for v in vs), default=1.0)
    sub.status = Submission.Status.PENDING
    sub.save(update_fields=["ai_flagged", "ai_confidence", "status"])
    w = sub.work
    w.reported_stage = sub.stage
    stages = [v.ai_stage for v in vs if v.scene_ok and v.ai_stage]
    if stages:
        w.ai_stage = max(set(stages), key=stages.count)
    w.risk_score = round(1 - sub.ai_confidence, 3)
    w.status = Work.Status.FLAGGED if sub.ai_flagged else Work.Status.ACTIVE  # ACTIVE = waiting for the officer
    w.save(update_fields=["reported_stage", "ai_stage", "risk_score", "status"])
    return sub
