"""REST API (JSON over HTTPS) for the offline field app and the dashboard.

Photo flow: the Talati uploads ONE SET of 3 photos per step (POST /api/submissions/). The TDO / DDO approves the
set or asks to re-take only some of the photos (POST /api/submissions/<id>/review/, instruction compulsory).
The next step unlocks only after approval.
"""
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Avg, Count
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from verification.pipeline import finalize_submission, verify_photo

from . import notify, roles
from .models import AuditLog, Notification, OfficerAction, Photo, Submission, Verification, Work
from .sequence import SIDES, STEPS, label, step, target_point

MIN_INSTRUCTION = 5


def contacts_for(user):
    """Who a Talati can call: the TDO(s) of their taluka, then the DDO office."""
    out = []
    t = roles.taluka(user)
    if t:
        for u in User.objects.filter(is_active=True, profile__role=roles.TDO, profile__taluka=t):
            out.append({"role": "TDO", "name": u.get_full_name() or u.username, "phone": u.profile.phone,
                        "email": u.email, "designation": u.profile.designation or f"Taluka Development Officer, {t.name}"})
    for u in User.objects.filter(is_active=True, profile__role=roles.DDO)[:1]:
        out.append({"role": "DDO", "name": u.get_full_name() or u.username, "phone": u.profile.phone,
                    "email": u.email, "designation": u.profile.designation or "District Development Office"})
    return out


def step_state(w):
    """What the Talati must do next on this site."""
    st, pos = step(w.current_seq)
    if st is None or w.status == Work.Status.CLOSED:
        return {"state": "done", "seq": len(STEPS), "total": len(STEPS), "label": label(len(STEPS)), "label_gu": label(len(STEPS), "gu")}
    sub = w.open_submission()
    tlat, tlng, kind = target_point(w, pos)
    out = {"seq": w.current_seq, "total": len(STEPS), "stage": st, "position": pos,
           "label": label(w.current_seq), "label_gu": label(w.current_seq, "gu"), "label_hi": label(w.current_seq, "hi"),
           "target": {"lat": tlat, "lng": tlng, "kind": kind}, "state": "capture", "sides": [1, 2, 3]}
    if sub and sub.status == Submission.Status.PENDING:
        out.update(state="waiting", submitted_at=sub.submitted_at, submission=sub.pk)
    elif sub and sub.status == Submission.Status.RECAPTURE:
        flagged = [p.side for p in sub.current_photos() if p.officer_flag]
        out.update(state="recapture", sides=flagged or [1, 2, 3], instruction=sub.instruction, submission=sub.pk,
                   reviewed_by=(sub.reviewed_by.get_full_name() or sub.reviewed_by.username) if sub.reviewed_by else "")
    return out


def work_json(w):
    return {
        "work_id": w.work_id, "title": w.title, "scheme": w.scheme.code, "village": w.village.name, "village_gu": w.village.name_gu,
        "taluka": w.village.taluka.name, "work_type": w.work_type, "sanctioned_lat": w.sanctioned_lat, "sanctioned_lng": w.sanctioned_lng,
        "end_lat": w.end_lat, "end_lng": w.end_lng, "geofence_m": w.geofence_m, "status": w.status,
        "photo_count": w.photos.filter(superseded=False).count(), "step": step_state(w),
    }


@api_view(["GET"])
def works(request):
    """Talati: only the sites assigned to them · TDO: own taluka · DDO: all."""
    qs = roles.scope_works(Work.objects.select_related("village__taluka", "scheme"), request.user).order_by("work_id")
    return Response({"works": [work_json(w) for w in qs[:300]], "contacts": contacts_for(request.user)})


def _side_payload(request, k):
    img = request.FILES.get(f"image_{k}")
    if img is None:
        return None
    f = lambda key: request.data.get(f"{key}_{k}")
    num = lambda key: float(f(key)) if f(key) not in (None, "", "null") else None
    cap = parse_datetime(f("captured_at") or "") or timezone.now()
    return {"image": img, "lat": num("lat"), "lng": num("lng"), "acc": num("accuracy"), "captured_at": cap,
            "in_app": str(f("in_app") or "true").lower() != "false"}


@api_view(["POST"])
def submit_set(request):
    """Upload a set of photos for the site's current step. Idempotent on client_uuid (offline queue retries)."""
    uuid = request.data.get("client_uuid") or None
    if uuid:
        done = Submission.objects.filter(client_uuid=uuid).first()
        if done:
            return Response(submission_json(done), status=200)
    work = get_object_or_404(Work.objects.select_related("village__taluka"), work_id=request.data.get("work_id"))
    if not roles.is_field(request.user) or work.assigned_to_id != request.user.id:
        return Response({"detail": "This site is not assigned to you. Ask your TDO to assign it."}, status=403)
    try:
        seq = int(request.data.get("seq"))
    except (TypeError, ValueError):
        return Response({"detail": "seq required"}, status=400)
    if work.status == Work.Status.CLOSED or seq != work.current_seq:
        return Response({"detail": f"This site is now at step {work.current_seq + 1}: {label(work.current_seq)}. Refresh the app."}, status=409)
    st, pos = step(seq)
    sides = {k: _side_payload(request, k) for k in range(1, SIDES + 1)}
    sides = {k: v for k, v in sides.items() if v}
    with transaction.atomic():
        sub = work.open_submission()
        if sub and sub.status == Submission.Status.PENDING:
            return Response({"detail": "This step is already waiting for the officer's review."}, status=409)
        if sub and sub.status == Submission.Status.RECAPTURE:
            need = {p.side for p in sub.current_photos() if p.officer_flag} or {1, 2, 3}
            if not need <= set(sides):
                return Response({"detail": f"Re-take photo(s) {sorted(need)} are required."}, status=400)
            for p in sub.current_photos().filter(side__in=list(sides)):
                p.superseded = True
                p.save(update_fields=["superseded"])
            sub.round += 1
            sub.client_uuid, sub.submitted_at, sub.status = uuid, timezone.now(), Submission.Status.PENDING
            sub.save()
        else:
            if set(sides) != set(range(1, SIDES + 1)):
                return Response({"detail": f"All {SIDES} photos (three sides of the site) must be uploaded together."}, status=400)
            sub = Submission.objects.create(work=work, seq=seq, stage=st, position=pos, client_uuid=uuid, submitted_by=request.user)
        now = timezone.now()
        new = []
        for k, d in sorted(sides.items()):
            new.append(Photo.objects.create(
                work=work, submission=sub, side=k, image=d["image"], uploaded_by=request.user, reported_stage=st, angle=pos,
                lat=d["lat"], lng=d["lng"], gps_accuracy_m=d["acc"], captured_at=d["captured_at"], uploaded_at=now,
                captured_in_app=d["in_app"]))
    for p in new:
        verify_photo(p, request=request)
    finalize_submission(sub)
    AuditLog.log("set_submitted", work=work, request=request,
                 detail=f"{sub.label()} round {sub.round}: sides {sorted(sides)} · AI {'FLAGGED' if sub.ai_flagged else 'pass'} ({sub.ai_confidence:.2f})")
    notify.submitted(sub)
    return Response(submission_json(sub), status=201)


def submission_json(sub):
    photos = []
    for p in sub.current_photos():
        v = getattr(p, "verification", None)
        photos.append({"side": p.side, "photo_id": p.pk, "image": p.image.url, "decision": v.decision if v else None,
                       "confidence": v.confidence if v else None, "reasons": v.reasons if v else [],
                       "reasons_gu": v.reasons_gu if v else [], "officer_flag": p.officer_flag})
    return {"id": sub.pk, "work_id": sub.work.work_id, "seq": sub.seq, "label": sub.label(), "label_gu": sub.label("gu"),
            "status": sub.status, "round": sub.round, "ai_flagged": sub.ai_flagged, "ai_confidence": sub.ai_confidence,
            "instruction": sub.instruction, "photos": photos, "next": step_state(sub.work)}


def review_submission(sub, officer, action, sides=None, instruction=""):
    """Shared by the API and the dashboard. Returns (ok, message)."""
    work = sub.work
    if not roles.can_edit_work(officer, work):
        return False, "Only the DDO or this taluka's TDO can review this site."
    if sub.status != Submission.Status.PENDING:
        return False, "This set has already been reviewed."
    instruction = (instruction or "").strip()
    now = timezone.now()
    with transaction.atomic():
        if action == "approve":
            sub.status, sub.reviewed_by, sub.reviewed_at = Submission.Status.APPROVED, officer, now
            sub.save()
            sub.photos.update(officer_flag=False)
            work.current_seq = sub.seq + 1
            work.status = Work.Status.CLOSED if work.current_seq >= len(STEPS) else Work.Status.VERIFIED
            work.save(update_fields=["current_seq", "status"])
            OfficerAction.objects.create(work=work, submission=sub, officer=officer, action="approve",
                                         agreed_with_ai=not sub.ai_flagged, reason=instruction)
            AuditLog.log("set_approved", work=work, user=officer, detail=f"{sub.label()} round {sub.round}" + (f" · {instruction}" if instruction else ""))
            notify.approved(sub, officer)
            return True, f"{work.work_id} · {sub.label()} approved." + ("" if work.status == "closed" else f" Next: {label(work.current_seq)}.")
        if action == "recapture":
            sides = sorted({int(s) for s in (sides or []) if str(s).isdigit() and 1 <= int(s) <= SIDES})
            if not sides:
                return False, "Tick the photo(s) that must be re-taken."
            if len(instruction) < MIN_INSTRUCTION:
                return False, "An instruction for the Talati is compulsory (what to fix and how)."
            current = list(sub.current_photos())
            for p in current:
                p.officer_flag = p.side in sides
                p.save(update_fields=["officer_flag"])
            sub.status, sub.reviewed_by, sub.reviewed_at, sub.instruction = Submission.Status.RECAPTURE, officer, now, instruction
            sub.save()
            work.status = Work.Status.RECAPTURE
            work.save(update_fields=["status"])
            OfficerAction.objects.create(work=work, submission=sub, officer=officer, action="recapture",
                                         agreed_with_ai=sub.ai_flagged, reason=instruction)
            AuditLog.log("set_recapture", work=work, user=officer, detail=f"{sub.label()} sides {sides}: {instruction}")
            notify.recapture(sub, officer, sides)
            return True, f"{work.work_id}: re-take of photo {', '.join(map(str, sides))} requested."
    return False, "Unknown action"


@api_view(["POST"])
def review(request, sub_id):
    sub = get_object_or_404(Submission.objects.select_related("work__village__taluka"), pk=sub_id)
    ok, msg = review_submission(sub, request.user, request.data.get("action"), request.data.get("sides") or [],
                                request.data.get("instruction", ""))
    return Response({"ok": ok, "detail": msg, "submission": submission_json(sub)}, status=200 if ok else 400)


@api_view(["GET"])
def history(request):
    """Every photo the user may see (Talati: only their assigned sites), newest first."""
    qs = Photo.objects.select_related("work__village", "verification", "submission").filter(
        work__in=roles.scope_works(Work.objects.all(), request.user))
    if request.GET.get("work_id"):
        qs = qs.filter(work__work_id=request.GET["work_id"])
    out = []
    for p in qs.order_by("-captured_at")[:int(request.GET.get("limit", 200))]:
        v = getattr(p, "verification", None)
        sub = p.submission
        out.append({
            "id": p.id, "work_id": p.work.work_id, "title": p.work.title, "village": p.work.village.name,
            "image": p.image.url, "thumb": thumb_url(p), "reported_stage": p.reported_stage, "angle": p.angle, "side": p.side,
            "step": sub.label() if sub else "", "step_gu": sub.label("gu") if sub else "", "set_status": sub.status if sub else None,
            "superseded": p.superseded, "officer_flag": p.officer_flag, "instruction": sub.instruction if sub and p.officer_flag else "",
            "captured_at": p.captured_at, "uploaded_at": p.uploaded_at, "lat": p.lat, "lng": p.lng, "accuracy": p.gps_accuracy_m,
            "decision": v.decision if v else None, "confidence": v.confidence if v else None, "ai_stage": v.ai_stage if v else None,
            "distance_m": v.distance_m if v else None, "scene_ok": v.scene_ok if v else None,
            "site_score": v.site_score if v else None, "looks_like": v.scene_labels if v else [],
            "reasons": v.reasons if v else [], "reasons_gu": v.reasons_gu if v else [],
        })
    return Response(out)


@api_view(["GET"])
def notifications(request):
    qs = Notification.objects.filter(user=request.user)
    unread = qs.filter(read_at=None).count()
    items = [{"id": n.pk, "kind": n.kind, "title": n.title, "body": n.body, "title_gu": n.title_gu, "body_gu": n.body_gu,
              "level": n.level, "link": n.link, "work_id": n.work.work_id if n.work_id else None,
              "created_at": n.created_at, "read": n.read_at is not None} for n in qs.select_related("work")[:40]]
    return Response({"unread": unread, "items": items})


@api_view(["POST"])
def notifications_read(request):
    qs = Notification.objects.filter(user=request.user, read_at=None)
    ids = request.data.get("ids")
    if ids:
        qs = qs.filter(pk__in=ids)
    n = qs.update(read_at=timezone.now())
    return Response({"marked": n})


@api_view(["GET"])
def stats(request):
    qs = roles.scope_works(Work.objects.all(), request.user)
    week = timezone.now() - timezone.timedelta(days=7)
    v = Verification.objects.filter(photo__work__in=qs)
    return Response({
        "works": qs.count(),
        "photos_week": Photo.objects.filter(work__in=qs, uploaded_at__gte=week).count(),
        "awaiting_review": Submission.objects.filter(work__in=qs, status="pending").count(),
        "ai_flagged": Submission.objects.filter(work__in=qs, status="pending", ai_flagged=True).count(),
        "avg_confidence": v.aggregate(a=Avg("confidence"))["a"],
        "by_status": list(qs.values("status").annotate(n=Count("id"))),
    })


def thumb_url(photo, size=320):
    """Small JPEG (made once, kept in the same storage as the photo) so history and review load fast on village networks."""
    from django.core.files.base import ContentFile
    from django.core.files.storage import default_storage
    if photo.thumb:
        return default_storage.url(photo.thumb)
    try:
        import cv2
        import numpy as np
        with photo.image.open("rb") as fh:
            img = cv2.imdecode(np.frombuffer(fh.read(), np.uint8), cv2.IMREAD_COLOR)
        h, w = img.shape[:2]
        s = size / max(h, w)
        ok, buf = cv2.imencode(".jpg", cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 80])
        import os
        root, _ = os.path.splitext(photo.image.name)
        name = default_storage.save(f"thumbs/{root.split('/', 1)[-1]}_{size}.jpg", ContentFile(buf.tobytes()))
        type(photo).objects.filter(pk=photo.pk).update(thumb=name)
        photo.thumb = name
        return default_storage.url(name)
    except Exception:
        return photo.image.url
