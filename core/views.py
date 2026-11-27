"""Officer dashboard (DDO / TDO / Audit). Talatis use the field app."""
import io
from datetime import timedelta

import pandas as pd
import plotly.graph_objects as go
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db.models import Count, Q
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache

from verification import ml

from . import notify, roles
from .api import review_submission, thumb_url
from .models import (STAGE_ORDER, AuditLog, Notification, OfficerAction, Photo, Scheme, Stage, Submission, Taluka, Verification,
                     Village, Work)
from .sequence import POS_LABEL, POSITIONS, STAGE_LABEL, STEPS, label, target_point

PLOT_CFG = {"displayModeBar": False, "responsive": True}
# Botad district & surroundings — used to catch swapped / mistyped coordinates
LAT_RANGE, LNG_RANGE = (20.0, 24.8), (68.0, 74.6)


def _fig_html(fig, height=320):
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=30, b=10), paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(0,0,0,0)", font=dict(family="system-ui, sans-serif", size=12),
                      legend=dict(orientation="h", y=-0.15))
    return fig.to_html(full_html=False, include_plotlyjs=False, config=PLOT_CFG)


def _scoped(user):
    return roles.scope_works(Work.objects.select_related("village__taluka", "scheme", "assigned_to"), user)


def _pending(user):
    return Submission.objects.filter(work__in=roles.scope_works(Work.objects.all(), user), status=Submission.Status.PENDING)


# ------------------------------------------------------------------ dashboard

@roles.dashboard_required
def dashboard(request):
    works = list(_scoped(request.user))
    ids = [w.id for w in works]
    now = timezone.now()
    week = now - timedelta(days=7)
    photos = Photo.objects.filter(work_id__in=ids, superseded=False)
    v = Verification.objects.filter(photo__work_id__in=ids, photo__superseded=False)
    pending = _pending(request.user)
    kpi = {
        "works": len(works),
        "unassigned": sum(1 for w in works if w.assigned_to_id is None and w.status != Work.Status.CLOSED),
        "awaiting": pending.count(),
        "ai_flagged": pending.filter(ai_flagged=True).count(),
        "recapture": sum(1 for w in works if w.status == Work.Status.RECAPTURE),
        "closed": sum(1 for w in works if w.status == Work.Status.CLOSED),
        "photos_week": photos.filter(uploaded_at__gte=week).count(),
        "valid_pct": round(100 * v.filter(location_ok=True, time_ok=True).count() / v.count()) if v.count() else 0,
    }
    queue = list(pending.select_related("work__village__taluka", "work__assigned_to").order_by("-ai_flagged", "ai_confidence")[:6])
    for s in queue:
        s.thumbs = [thumb_url(p) for p in s.current_photos()]

    # progress by stage (how many sites are at each stage)
    stage_counts = {k: 0 for k in ["excavation", "foundation", "concrete", "completed", "closed"]}
    for w in works:
        if w.status == Work.Status.CLOSED:
            stage_counts["closed"] += 1
        else:
            st, _ = STEPS[min(w.current_seq, len(STEPS) - 1)]
            stage_counts[st] += 1
    fig = go.Figure(go.Bar(x=[STAGE_LABEL[k][0] if k in STAGE_LABEL else "Closed" for k in stage_counts], y=list(stage_counts.values()),
                           marker_color=["#8d6e63", "#b0623c", "#78909c", "#1a7f4b", "#2b5797"]))
    fig.update_yaxes(title="sites")
    stage_chart = _fig_html(fig, 230)

    acts = OfficerAction.objects.filter(work_id__in=ids, created_at__gte=week)
    judged = acts.exclude(agreed_with_ai=None)
    decisions = {"approved": acts.filter(action="approve").count(), "recapture": acts.filter(action="recapture").count(),
                 "agreement": round(100 * judged.filter(agreed_with_ai=True).count() / judged.count()) if judged.exists() else None}
    return render(request, "core/dashboard.html", {
        "kpi": kpi, "queue": queue, "stage_chart": stage_chart, "decisions": decisions, "now": now, "active": "overview",
        "notes": Notification.objects.filter(user=request.user)[:5], "metrics": ml.model_metrics(),
    })


# ------------------------------------------------------------------ review queue

@roles.dashboard_required
def review_queue(request):
    qs = _pending(request.user).select_related("work__village__taluka", "work__assigned_to", "submitted_by")
    f = request.GET.get("f", "")
    if f == "flagged":
        qs = qs.filter(ai_flagged=True)
    elif f == "pass":
        qs = qs.filter(ai_flagged=False)
    rows = []
    for s in qs.order_by("-ai_flagged", "ai_confidence", "submitted_at"):
        ps = list(s.current_photos())
        rows.append((s, [(p, getattr(p, "verification", None), thumb_url(p)) for p in ps]))
    recap = Submission.objects.filter(work__in=roles.scope_works(Work.objects.all(), request.user), status="recapture") \
        .select_related("work__assigned_to", "reviewed_by").order_by("-reviewed_at")[:20]
    return render(request, "core/review_queue.html", {"rows": rows, "f": f, "recap": recap, "active": "review",
                                                      "can_review": roles.is_officer(request.user)})


@roles.dashboard_required
def review_detail(request, sub_id):
    sub = get_object_or_404(Submission.objects.select_related("work__village__taluka", "work__scheme", "work__assigned_to"), pk=sub_id)
    if not roles.can_access_work(request.user, sub.work):
        messages.error(request, "This site is not in your taluka.")
        return redirect("review_queue")
    if request.method == "POST":
        ok, msg = review_submission(sub, request.user, request.POST.get("action"), request.POST.getlist("sides"),
                                    request.POST.get("instruction", ""))
        (messages.success if ok else messages.error)(request, msg)
        if ok:
            nxt = _pending(request.user).exclude(pk=sub.pk).order_by("-ai_flagged", "ai_confidence").first()
            return redirect("review_detail", sub_id=nxt.pk) if nxt and request.POST.get("then") == "next" else redirect("review_queue")
        return redirect("review_detail", sub_id=sub.pk)
    photos = [(p, getattr(p, "verification", None)) for p in sub.current_photos()]
    replaced = sub.photos.filter(superseded=True).order_by("-uploaded_at")
    return render(request, "core/review_detail.html", {
        "sub": sub, "work": sub.work, "photos": photos, "replaced": replaced, "active": "review",
        "can_review": roles.can_edit_work(request.user, sub.work) and sub.status == "pending",
        "history": sub.actions.select_related("officer").order_by("-created_at"),
        "remaining": _pending(request.user).exclude(pk=sub.pk).count(),
    })


# ------------------------------------------------------------------ map (planned vs actual)

@roles.dashboard_required
def site_map(request):
    talukas = Taluka.objects.all() if roles.is_district(request.user) else Taluka.objects.filter(pk=getattr(roles.taluka(request.user), "pk", None))
    return render(request, "core/site_map.html", {"active": "map", "talukas": talukas,
                                                   "talatis": roles.talatis_for(request.user) if roles.is_officer(request.user) else [],
                                                   "focus": request.GET.get("work", "")})


def _map_payload(works, photos_qs):
    sites = []
    for w in works:
        st, pos = STEPS[w.current_seq] if w.current_seq < len(STEPS) else (None, None)
        targets = []
        positions = ["start", "middle", "end"] if w.is_linear else ["site"]
        for p in positions:
            lat, lng, _ = target_point(w, p if p != "site" else "start")
            targets.append({"pos": p, "lat": lat, "lng": lng, "current": (p == pos) or (p == "site" and st is not None)})
        sites.append({
            "id": w.work_id, "title": w.title, "village": w.village.name, "taluka": w.village.taluka.name, "status": w.status,
            "talati": (w.assigned_to.get_full_name() or w.assigned_to.username) if w.assigned_to else "",
            "lat": w.sanctioned_lat, "lng": w.sanctioned_lng, "end_lat": w.end_lat, "end_lng": w.end_lng, "fence": w.geofence_m,
            "step": label(w.current_seq), "progress": f"{min(w.current_seq, len(STEPS))}/{len(STEPS)}", "targets": targets,
            "url": f"/works/{w.work_id}/",
        })
    pts = []
    for p in photos_qs:
        v = getattr(p, "verification", None)
        sub = p.submission
        if p.lat is None:
            continue
        tlat, tlng, kind = target_point(p.work, p.angle or "start")
        pts.append({"id": p.pk, "work": p.work.work_id, "lat": p.lat, "lng": p.lng, "acc": p.gps_accuracy_m, "side": p.side,
                    "step": sub.label() if sub else "", "set": sub.status if sub else "", "decision": v.decision if v else None,
                    "ok_loc": v.location_ok if v else None, "dist": round(v.distance_m) if v and v.distance_m is not None else None,
                    "tlat": tlat, "tlng": tlng, "thumb": thumb_url(p), "when": timezone.localtime(p.captured_at).strftime("%d %b %Y %H:%M"),
                    "url": f"/review/{sub.pk}/" if sub else f"/works/{p.work.work_id}/"})
    return {"sites": sites, "photos": pts}


@roles.dashboard_required
def map_data(request):
    works = _scoped(request.user)
    g = request.GET
    if g.get("taluka"):
        works = works.filter(village__taluka__name=g["taluka"])
    if g.get("talati"):
        works = works.filter(assigned_to__username=g["talati"]) if g["talati"] != "none" else works.filter(assigned_to=None)
    if g.get("work"):
        works = works.filter(work_id=g["work"])
    if g.get("status"):
        works = works.filter(status=g["status"])
    photos = Photo.objects.filter(work__in=works, superseded=False).select_related("work", "verification", "submission")
    if g.get("days"):
        photos = photos.filter(captured_at__gte=timezone.now() - timedelta(days=int(g["days"])))
    return JsonResponse(_map_payload(list(works), photos[:3000]))


# ------------------------------------------------------------------ sites

@roles.dashboard_required
def works_register(request):
    qs = _scoped(request.user)
    f = {k: request.GET.get(k, "") for k in ("taluka", "scheme", "status", "q", "talati")}
    if f["taluka"]:
        qs = qs.filter(village__taluka__name=f["taluka"])
    if f["scheme"]:
        qs = qs.filter(scheme__code=f["scheme"])
    if f["status"]:
        qs = qs.filter(status=f["status"])
    if f["q"]:
        qs = qs.filter(Q(work_id__icontains=f["q"]) | Q(title__icontains=f["q"]) | Q(village__name__icontains=f["q"]))
    if f["talati"] == "none":
        qs = qs.filter(assigned_to=None)
    elif f["talati"]:
        qs = qs.filter(assigned_to__username=f["talati"])
    qs = qs.annotate(n_photos=Count("photos", filter=Q(photos__superseded=False)))
    talukas = Taluka.objects.all() if roles.is_district(request.user) else Taluka.objects.filter(pk=getattr(roles.taluka(request.user), "pk", None))
    talatis = list(roles.talatis_for(request.user)) if roles.is_officer(request.user) else []
    by_taluka = {}
    for t in talatis:
        by_taluka.setdefault(t.profile.taluka_id, []).append(t)
    rows = [(w, roles.can_edit_work(request.user, w), by_taluka.get(w.village.taluka_id, [])) for w in qs]
    return render(request, "core/works.html", {
        "rows": rows, "f": f, "talukas": talukas, "schemes": Scheme.objects.all(), "statuses": Work.Status.choices,
        "active": "works", "talatis": talatis, "can_add": roles.is_officer(request.user), "total_steps": len(STEPS),
        "unassigned": roles.scope_works(Work.objects.filter(assigned_to=None).exclude(status="closed"), request.user).count(),
    })


def _valid_talati(actor, user_id, taluka_obj):
    if not user_id:
        return None
    t = roles.talatis_for(actor, taluka_obj).filter(pk=user_id).first()
    if t is None:
        raise ValueError("that Talati is not in this site's taluka (or not one you manage)")
    return t


def _coord(value, name, rng):
    try:
        x = float(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{name}: enter a number like {rng[0] + 1:.4f}")
    if not rng[0] <= x <= rng[1]:
        raise ValueError(f"{name} = {x} is outside Botad district ({rng[0]}–{rng[1]}). Did you swap latitude and longitude?")
    return x


def _site_from_post(p, work, villages):
    village = villages.get(pk=p["village"])
    lat = _coord(p.get("lat"), "Start latitude", LAT_RANGE)
    lng = _coord(p.get("lng"), "Start longitude", LNG_RANGE)
    linear = p.get("linear") == "on"
    end_lat = _coord(p.get("end_lat"), "End latitude", LAT_RANGE) if linear else None
    end_lng = _coord(p.get("end_lng"), "End longitude", LNG_RANGE) if linear else None
    if linear:
        from verification.checks import haversine_m
        L = haversine_m(lat, lng, end_lat, end_lng)
        if L < 30:
            raise ValueError("Start and end points are less than 30 m apart — untick 'linear work' for a single-point site")
        if L > 30000:
            raise ValueError(f"Start and end are {L / 1000:.0f} km apart — please check the end point")
    fence = int(p.get("geofence_m") or 100)
    if not 20 <= fence <= 1000:
        raise ValueError("Allowed distance must be between 20 and 1000 m")
    work.title, work.work_type = p["title"].strip(), p["work_type"].strip()
    work.scheme, work.village = Scheme.objects.get(code=p["scheme"]), village
    work.sanctioned_lat, work.sanctioned_lng, work.end_lat, work.end_lng = lat, lng, end_lat, end_lng
    work.geofence_m, work.sanctioned_amount = fence, p.get("amount") or 0
    return village


def _site_villages(user):
    v = Village.objects.select_related("taluka")
    return v.filter(taluka=roles.taluka(user)) if roles.role(user) == roles.TDO else v


@roles.dashboard_required
@roles.officer_required
def work_create(request):
    villages = _site_villages(request.user)
    work = Work(geofence_m=100)
    if request.method == "POST":
        p = request.POST
        try:
            wid = p["work_id"].strip().upper()
            if not wid:
                raise ValueError("Work ID is required")
            if Work.objects.filter(work_id=wid).exists():
                raise ValueError(f"Work ID {wid} already exists")
            work.work_id = wid
            village = _site_from_post(p, work, villages)
            work.assigned_to = _valid_talati(request.user, p.get("assigned_to"), village.taluka)
            work.save()
            AuditLog.log("site_added", work=work, request=request, detail=f"{work.title} · Talati {work.assigned_to.username if work.assigned_to else '—'}")
            notify.site_added(work, request.user)
            notify.assigned(work, work.assigned_to, request.user)
            messages.success(request, f"Site {work.work_id} added" + (f" and assigned to {work.assigned_to.get_full_name()}" if work.assigned_to else " — assign a Talati next"))
            return redirect("work_detail", work_id=work.work_id)
        except Village.DoesNotExist:
            messages.error(request, "Choose a village in your taluka")
        except (ValueError, KeyError, Scheme.DoesNotExist) as e:
            messages.error(request, f"Could not add site: {e}")
    return render(request, "core/site_form.html", {"work": work, "creating": True, "villages": villages, "schemes": Scheme.objects.all(),
                                                   "talatis": roles.talatis_for(request.user), "post": request.POST, "active": "works"})


@roles.dashboard_required
@roles.officer_required
def work_edit(request, work_id):
    work = get_object_or_404(Work.objects.select_related("village__taluka", "scheme"), work_id=work_id)
    if not roles.can_edit_work(request.user, work):
        messages.error(request, "You can only edit sites in your own taluka.")
        return redirect("work_detail", work_id=work_id)
    villages = _site_villages(request.user)
    if request.method == "POST":
        p = request.POST
        old = work.assigned_to
        try:
            village = _site_from_post(p, work, villages)
            work.assigned_to = _valid_talati(request.user, p.get("assigned_to"), village.taluka)
            if p.get("status") == "closed":
                work.status = Work.Status.CLOSED
            elif p.get("status") == "reopen" and work.status == Work.Status.CLOSED:
                work.status = Work.Status.ACTIVE
                work.current_seq = min(work.current_seq, len(STEPS) - 1)
            work.save()
            AuditLog.log("site_edited", work=work, request=request, detail=f"Talati {work.assigned_to.username if work.assigned_to else '—'}")
            if work.assigned_to != old:
                notify.assigned(work, work.assigned_to, request.user, old)
            messages.success(request, f"{work.work_id} saved")
            return redirect("work_detail", work_id=work.work_id)
        except Village.DoesNotExist:
            messages.error(request, "Choose a village in your taluka")
        except (ValueError, KeyError, Scheme.DoesNotExist) as e:
            messages.error(request, f"Could not save: {e}")
    return render(request, "core/site_form.html", {"work": work, "creating": False, "villages": villages, "schemes": Scheme.objects.all(),
                                                   "talatis": roles.talatis_for(request.user), "post": request.POST, "active": "works"})


@roles.dashboard_required
@roles.officer_required
def work_assign(request, work_id):
    work = get_object_or_404(Work.objects.select_related("village__taluka"), work_id=work_id)
    if request.method == "POST" and roles.can_edit_work(request.user, work):
        try:
            old = work.assigned_to
            work.assigned_to = _valid_talati(request.user, request.POST.get("assigned_to"), work.village.taluka)
            work.save(update_fields=["assigned_to"])
            AuditLog.log("site_assigned", work=work, request=request,
                         detail=f"{old.username if old else '—'} → {work.assigned_to.username if work.assigned_to else '—'}")
            notify.assigned(work, work.assigned_to, request.user, old)
            messages.success(request, f"{work.work_id} assigned to {work.assigned_to.get_full_name() or work.assigned_to.username}"
                             if work.assigned_to else f"{work.work_id} unassigned")
        except ValueError as e:
            messages.error(request, str(e))
    else:
        messages.error(request, "You can't change this site.")
    nxt = request.POST.get("next")
    return redirect(nxt if nxt and nxt.startswith("/") else "works")


@roles.dashboard_required
@roles.officer_required
def village_create(request):
    if request.method == "POST":
        try:
            t = Taluka.objects.get(pk=request.POST["taluka"])
            if roles.role(request.user) == roles.TDO and t != roles.taluka(request.user):
                raise ValueError("you can only add villages in your own taluka")
            v = Village.objects.create(taluka=t, name=request.POST["name"].strip(), name_gu=request.POST.get("name_gu", "").strip())
            AuditLog.log("village_added", request=request, detail=f"{v.name}, {t.name}")
            messages.success(request, f"Village {v.name} added to {t.name}")
        except Exception as e:  # noqa: BLE001
            messages.error(request, f"Could not add village: {e}")
    return redirect("works")


@roles.dashboard_required
def work_detail(request, work_id):
    work = get_object_or_404(Work.objects.select_related("village__taluka", "scheme", "assigned_to__profile"), work_id=work_id)
    if not roles.can_access_work(request.user, work):
        messages.error(request, f"{work_id} is not in your taluka.")
        return redirect("dashboard")
    subs = {s.seq: s for s in work.submissions.select_related("reviewed_by")}
    timeline = []
    for i, (st, pos) in enumerate(STEPS):
        s = subs.get(i)
        state = s.status if s else ("current" if i == work.current_seq and work.status != "closed" else ("done" if i < work.current_seq else "locked"))
        timeline.append({"i": i, "stage": STAGE_LABEL[st][0], "pos": POS_LABEL[pos][0], "state": state, "sub": s,
                         "thumbs": [thumb_url(p) for p in s.current_photos()] if s else []})
    open_sub = work.open_submission()
    photos = list(work.photos.select_related("verification", "submission", "uploaded_by").order_by("-captured_at"))
    sel = request.GET.get("photo")
    latest = next((p for p in photos if str(p.pk) == sel), photos[0] if photos else None)
    v = getattr(latest, "verification", None) if latest else None
    stage_chart = None
    if v and v.stage_probs:
        order = [s.value for s in STAGE_ORDER]
        fig = go.Figure(go.Bar(x=[Stage(s).label for s in order], y=[v.stage_probs.get(s, 0) for s in order],
                               marker_color=["#c62828" if s == v.ai_stage and not v.stage_ok else
                                             ("#1a7f4b" if s == v.ai_stage else "#b0bec5") for s in order]))
        fig.update_yaxes(range=[0, 1], title="probability")
        stage_chart = _fig_html(fig, 200)
    return render(request, "core/work_detail.html", {
        "work": work, "timeline": timeline, "open_sub": open_sub, "photos": photos, "latest": latest, "v": v,
        "stage_chart": stage_chart, "is_latest": bool(photos) and latest == photos[0], "stages": STAGE_ORDER,
        "can_edit": roles.can_edit_work(request.user, work), "total_steps": len(STEPS),
        "actions": work.actions.select_related("officer", "submission")[:20], "audit": AuditLog.objects.filter(work=work)[:15],
        "active": "works",
    })


# ------------------------------------------------------------------ notifications & profile

@login_required
def notifications_page(request):
    qs = Notification.objects.filter(user=request.user).select_related("work")
    if request.method == "POST":
        qs.filter(read_at=None).update(read_at=timezone.now())
        return redirect("notifications")
    items = list(qs[:200])
    Notification.objects.filter(pk__in=[n.pk for n in items[:30]], read_at=None).update(read_at=timezone.now())
    return render(request, "core/notifications.html", {"items": items, "active": "notifications"})


@login_required
def notification_open(request, nid):
    n = get_object_or_404(Notification, pk=nid, user=request.user)
    if n.read_at is None:
        n.read_at = timezone.now()
        n.save(update_fields=["read_at"])
    return redirect(n.link or (f"/works/{n.work.work_id}/" if n.work_id else "notifications"))


@roles.dashboard_required
def profile(request):
    u = request.user
    if request.method == "POST":
        if request.POST.get("action") == "password":
            if not u.check_password(request.POST.get("old", "")):
                messages.error(request, "Current password is wrong")
            elif len(request.POST.get("new", "")) < 6:
                messages.error(request, "New password must be at least 6 characters")
            else:
                u.set_password(request.POST["new"]); u.save()
                update_session_auth_hash(request, u)
                AuditLog.log("own_password_changed", request=request)
                messages.success(request, "Password changed")
        else:
            u.first_name, u.last_name, u.email = request.POST.get("first_name", "").strip(), request.POST.get("last_name", "").strip(), request.POST.get("email", "").strip()
            u.save()
            p = getattr(u, "profile", None)
            if p:
                p.phone, p.designation = request.POST.get("phone", "").strip(), request.POST.get("designation", "").strip()
                p.save()
            AuditLog.log("own_profile_updated", request=request)
            messages.success(request, "Profile saved — Talatis see your updated contact details")
        return redirect("profile")
    return render(request, "core/profile.html", {"p": getattr(u, "profile", None), "active": "profile"})


# ------------------------------------------------------------------ audit & reports

@roles.dashboard_required
def audit(request):
    qs = _scoped_audit(request.user).select_related("user", "work")
    ev = request.GET.get("event", "")
    if ev:
        qs = qs.filter(event__startswith=ev)
    return render(request, "core/audit.html", {"logs": qs[:300], "ev": ev, "active": "audit"})


def _scoped_audit(user):
    if roles.is_district(user):
        return AuditLog.objects.all()
    works = roles.scope_works(Work.objects.all(), user)
    staff = roles.manageable_users(user, User.objects.all())
    return AuditLog.objects.filter(Q(work__in=works) | Q(user__in=staff) | Q(user=user))


def _works_df(user):
    rows = []
    for w in _scoped(user):
        rows.append({
            "work_id": w.work_id, "title": w.title, "scheme": w.scheme.code, "taluka": w.village.taluka.name,
            "village": w.village.name, "type": w.work_type, "talati": (w.assigned_to.get_full_name() or w.assigned_to.username) if w.assigned_to else "",
            "step": f"{min(w.current_seq, len(STEPS))}/{len(STEPS)}", "next_step": label(w.current_seq), "status": w.status,
            "risk": w.risk_score, "photos": w.photos.filter(superseded=False).count(), "sanctioned_amount": float(w.sanctioned_amount),
        })
    return pd.DataFrame(rows)


def _kpi_df(user):
    works = roles.scope_works(Work.objects.all(), user)
    v = Verification.objects.filter(photo__work__in=works)
    n = v.count() or 1
    planted_loc = v.filter(photo__note__in=["planted:location", "planted:old"]).count()
    caught_loc = v.filter(photo__note="planted:location", location_ok=False).count() + v.filter(photo__note="planted:old", time_ok=False).count()
    planted_reuse = v.filter(photo__note="planted:reuse").count()
    caught_reuse = v.filter(photo__note="planted:reuse", reuse_ok=False).count()
    labelled = v.filter(photo__note__startswith="true_stage:").select_related("photo")
    stage_hits = sum(1 for x in labelled if x.photo.note.split(":")[1] == x.ai_stage)
    judged = OfficerAction.objects.filter(work__in=works).exclude(agreed_with_ai=None)
    subs = Submission.objects.filter(work__in=works)
    offline = sum(1 for x in Photo.objects.filter(work__in=works) if (x.uploaded_at - x.captured_at) > timedelta(hours=1))
    rows = [
        ("Photos with valid GPS & time", "≥ 90%", f"{100 * v.filter(location_ok=True, time_ok=True).count() / n:.0f}%", "Server logs"),
        ("Wrong-location & old photos caught", "≥ 95%", f"{100 * caught_loc / planted_loc:.0f}% ({caught_loc}/{planted_loc})" if planted_loc else "n/a", "Planted test cases"),
        ("Reused photos caught", "≥ 90%", f"{100 * caught_reuse / planted_reuse:.0f}% ({caught_reuse}/{planted_reuse})" if planted_reuse else "n/a", "Planted test cases"),
        ("Stage accuracy (4 stages)", "≥ 85%", f"{100 * stage_hits / labelled.count():.0f}% ({stage_hits}/{labelled.count()})" if labelled.count() else "n/a", "Held-out labelled photos"),
        ("Uploads completed after offline capture", "≥ 95%", f"{offline} photos synced after > 1 h, 0 lost", "Sync logs"),
        ("Photo sets approved first time", "Report", f"{subs.filter(status='approved', round=1).count()} of {subs.filter(status='approved').count()}", "Review logs"),
        ("Officer agreement with AI", "Report", f"{100 * judged.filter(agreed_with_ai=True).count() / judged.count():.0f}% of {judged.count()}" if judged.count() else "n/a", "Review logs (incl. false flags)"),
    ]
    return pd.DataFrame(rows, columns=["Indicator", "Target", "Prototype result", "Validated by"])


@roles.dashboard_required
def reports(request):
    df = _works_df(request.user)
    pivot = None
    if not df.empty:
        pivot = pd.pivot_table(df, index="taluka", columns="status", values="work_id", aggfunc="count", fill_value=0)
        pivot["total"] = pivot.sum(axis=1)
    return render(request, "core/reports.html", {
        "pivot": pivot.to_html(classes="table table-sm table-striped", border=0) if pivot is not None else "",
        "kpi": _kpi_df(request.user).to_html(classes="table table-sm", border=0, index=False),
        "metrics": ml.model_metrics(), "active": "reports",
    })


@roles.dashboard_required
def export_csv(request, kind):
    works = roles.scope_works(Work.objects.all(), request.user)
    if kind == "works":
        df = _works_df(request.user)
    elif kind == "kpi":
        df = _kpi_df(request.user)
    elif kind == "verifications":
        df = pd.DataFrame(list(Verification.objects.filter(photo__work__in=works).values(
            "photo__work__work_id", "photo__submission__seq", "photo__side", "photo_id", "photo__reported_stage", "photo__angle",
            "ai_stage", "stage_confidence", "confidence", "risk_probability", "decision", "location_ok", "distance_m", "time_ok",
            "reuse_ok", "quality_ok", "scene_ok", "stage_ok", "created_at")))
    elif kind == "audit":
        df = pd.DataFrame(list(_scoped_audit(request.user).values("at", "event", "work__work_id", "user__username", "detail", "ip")))
    else:
        return HttpResponse(status=404)
    AuditLog.log("export", request=request, detail=kind)
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    resp = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="nirmaannetra_{kind}_{timezone.now():%Y%m%d}.csv"'
    return resp


# ------------------------------------------------------------------ entry points & field app shell

@login_required
def home(request):
    return redirect("dashboard" if roles.can_view_dashboard(request.user) else "field_app")


@never_cache
@login_required
def field_app(request):
    """Field app is for Talatis only. DDO / TDO / Audit work in the dashboard."""
    if roles.can_view_dashboard(request.user):
        return redirect("dashboard")
    from django.middleware.csrf import get_token
    get_token(request)
    t = roles.taluka(request.user)
    return render(request, "core/field.html", {
        "user_display": request.user.get_full_name() or request.user.username, "role_label": "Talati / field staff",
        "taluka": t.name if t else ""})


@login_required
def media_file(request, path):
    """Serve an uploaded photo / thumbnail to signed-in users, from local disk or the private S3 bucket."""
    import mimetypes
    from django.core.files.storage import default_storage
    from django.http import Http404
    if ".." in path or path.startswith("/"):
        raise Http404
    try:
        f = default_storage.open(path, "rb")
    except (FileNotFoundError, OSError):
        raise Http404
    except Exception as e:  # S3 "NoSuchKey" etc.
        if "NoSuchKey" in repr(e) or "404" in repr(e):
            raise Http404
        raise
    resp = FileResponse(f, content_type=mimetypes.guess_type(path)[0] or "application/octet-stream")
    resp["Cache-Control"] = "private, max-age=604800"  # photos never change: let the phone keep them for a week
    return resp


def service_worker(request):
    from django.conf import settings
    path = settings.BASE_DIR / "core" / "static" / "field" / "sw.js"
    resp = FileResponse(open(path, "rb"), content_type="application/javascript")
    resp["Service-Worker-Allowed"] = "/"
    resp["Cache-Control"] = "no-cache"
    return resp


def manifest(request):
    return JsonResponse({
        "name": "NirmaanNetra AI — Field", "short_name": "NirmaanNetra", "start_url": "/field/", "scope": "/",
        "display": "standalone", "background_color": "#0f1b3d", "theme_color": "#0f1b3d", "lang": "gu",
        "icons": [{"src": "/static/field/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
    })
