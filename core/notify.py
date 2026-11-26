"""Notifications for DDO, TDO and Talati (in-app bell, field-app badge, browser notification)."""
from django.contrib.auth.models import User

from . import roles
from .models import Notification


def ddos():
    return User.objects.filter(is_active=True, profile__role=roles.DDO)


def tdos(taluka):
    return User.objects.filter(is_active=True, profile__role=roles.TDO, profile__taluka=taluka)


def send(users, kind, title, body="", title_gu="", body_gu="", work=None, link="", level="info", exclude=None):
    seen = set()
    out = []
    for u in users:
        if u is None or u.pk in seen or (exclude is not None and u.pk == exclude.pk):
            continue
        seen.add(u.pk)
        out.append(Notification(user=u, kind=kind, title=title[:160], body=body[:400], title_gu=title_gu[:160],
                                body_gu=body_gu[:400], work=work, link=link, level=level))
    Notification.objects.bulk_create(out)
    return len(out)


def _work_link(work):
    return f"/works/{work.work_id}/"


# ---------------------------------------------------------------- events

def submitted(sub):
    w = sub.work
    flagged = [p.side for p in sub.current_photos() if hasattr(p, "verification") and p.verification.decision == "flagged"]
    what = f"{w.work_id} · {sub.label()} — {'re-captured photos' if sub.round > 1 else '3 photos'} to review"
    body = f"{w.title}, {w.village.name}. " + (f"AI flagged side {', '.join(map(str, flagged))}." if flagged else "AI checks passed.")
    send(tdos(w.village.taluka), "submitted", what, body, work=w, link=f"/review/{sub.pk}/", level="warning" if flagged else "info")
    if flagged:  # district office sees AI-flagged sets too
        send(ddos(), "ai_flagged", f"AI flagged {w.work_id} ({w.village.taluka.name}) · {sub.label()}", body, work=w,
             link=f"/review/{sub.pk}/", level="warning")


def approved(sub, officer):
    w = sub.work
    from .sequence import label
    if w.status == "closed":
        send([w.assigned_to], "closed", f"{w.work_id}: all steps approved — site complete",
             f"{w.title}. Thank you.", f"{w.work_id}: બધાં પગલાં મંજૂર — કામ પૂર્ણ", work=w, level="success")
        send(list(tdos(w.village.taluka)) + list(ddos()), "closed", f"{w.work_id} completed and closed",
             f"{w.title}, {w.village.name} — final set approved by {officer.get_full_name() or officer.username}.",
             work=w, link=_work_link(w), level="success", exclude=officer)
        return
    send([w.assigned_to], "approved", f"✓ {w.work_id} · {sub.label()} approved",
         f"Next: {label(w.current_seq)} — take 3 photos.",
         f"✓ {w.work_id} · {sub.label('gu')} મંજૂર", f"હવે: {label(w.current_seq, 'gu')} — 3 ફોટા લો.", work=w, level="success")


def recapture(sub, officer, sides):
    w = sub.work
    s = ", ".join(map(str, sides))
    send([w.assigned_to], "recapture", f"⚠ {w.work_id} · {sub.label()}: re-take photo {s}",
         f"{officer.get_full_name() or officer.username}: {sub.instruction}",
         f"⚠ {w.work_id} · {sub.label('gu')}: ફોટો {s} ફરી લો", f"સૂચના: {sub.instruction}", work=w, level="warning")


def assigned(work, talati, actor, old=None):
    if talati:
        send([talati], "assigned", f"New site assigned: {work.work_id}", f"{work.title}, {work.village.name}. First step: {work.step_label()}.",
             f"નવું કામ સોંપાયું: {work.work_id}", f"{work.title}, {work.village.name_gu or work.village.name}", work=work, exclude=actor)
    if old and old != talati:
        send([old], "unassigned", f"{work.work_id} moved to another Talati", work.title,
             f"{work.work_id} બીજા તલાટીને સોંપાયું", work=work, exclude=actor)


def site_added(work, actor):
    who = actor.get_full_name() or actor.username
    if roles.role(actor) == roles.TDO:
        send(ddos(), "site_added", f"{who} added site {work.work_id}", f"{work.title}, {work.village.name}, {work.village.taluka.name}",
             work=work, link=_work_link(work))
    else:
        send(tdos(work.village.taluka), "site_added", f"DDO added site {work.work_id} in your taluka",
             f"{work.title}, {work.village.name}" + ("" if work.assigned_to else " — assign it to a Talati"), work=work,
             link=_work_link(work), level="warning" if not work.assigned_to else "info")


def user_added(user, actor):
    who = actor.get_full_name() or actor.username
    p = user.profile
    name = user.get_full_name() or user.username
    if roles.role(actor) == roles.TDO:
        send(ddos(), "user_added", f"{who} added Talati {name}", f"{p.taluka.name if p.taluka else ''} · {p.phone}", link=f"/users/{user.pk}/")
    elif p.role == roles.TALATI and p.taluka:
        send(tdos(p.taluka), "user_added", f"DDO added Talati {name} to your taluka", f"Mobile {p.phone or '—'} · assign sites to them.",
             link=f"/users/{user.pk}/")
