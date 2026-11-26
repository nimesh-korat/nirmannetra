"""User management.

DDO: creates and manages TDOs (one taluka each), Talatis (any taluka) and Audit users.
TDO: creates and manages the Talatis of their own taluka.
Users are never deleted (their uploads and decisions are evidence) — they are deactivated.
"""
from django.contrib import messages
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render

from . import notify, roles
from .models import AuditLog, Profile, Taluka, Work

ROLE_LABEL = dict(Profile.Role.choices)


def _talukas_for(actor):
    if roles.role(actor) == roles.TDO:
        t = roles.taluka(actor)
        return Taluka.objects.filter(pk=t.pk) if t else Taluka.objects.none()
    return Taluka.objects.all()


def _clean(actor, data, creating, target=None):
    """Validate the form. Returns dict of cleaned values or raises ValueError with a readable message."""
    out = {}
    if creating:
        u = data.get("username", "").strip().lower()
        if not u or not u.replace("_", "").replace(".", "").isalnum():
            raise ValueError("Username: letters, numbers, _ or . only")
        if User.objects.filter(username=u).exists():
            raise ValueError(f"Username '{u}' is already taken")
        out["username"] = u
        if len(data.get("password", "")) < 6:
            raise ValueError("Password must be at least 6 characters")
        out["password"] = data["password"]
    r = data.get("role") or (target.profile.role if target else "")
    if roles.role(actor) == roles.TDO:
        r = roles.TALATI  # TDO can only create / keep Talatis
    if r not in roles.creatable_roles(actor):
        raise ValueError("You can't give that role")
    out["role"] = r
    t = None
    if r in (roles.TDO, roles.TALATI):
        tid = data.get("taluka") or (roles.taluka(actor).pk if roles.role(actor) == roles.TDO and roles.taluka(actor) else None)
        t = _talukas_for(actor).filter(pk=tid).first() if tid else None
        if t is None:
            raise ValueError("Choose a taluka (you can only use your own taluka)")
    out["taluka"] = t
    out["first_name"] = data.get("first_name", "").strip()
    out["last_name"] = data.get("last_name", "").strip()
    if not out["first_name"]:
        raise ValueError("Name is required")
    out["phone"] = data.get("phone", "").strip()
    out["designation"] = data.get("designation", "").strip()
    out["email"] = data.get("email", "").strip()
    return out


@roles.dashboard_required
@roles.officer_required
def users_list(request):
    qs = roles.manageable_users(request.user, User.objects.select_related("profile__taluka"))
    f = {k: request.GET.get(k, "") for k in ("role", "taluka", "q", "state")}
    if f["role"]:
        qs = qs.filter(profile__role=f["role"])
    if f["taluka"]:
        qs = qs.filter(profile__taluka__name=f["taluka"])
    if f["q"]:
        qs = qs.filter(Q(username__icontains=f["q"]) | Q(first_name__icontains=f["q"]) | Q(last_name__icontains=f["q"]) | Q(profile__phone__icontains=f["q"]))
    if f["state"] == "inactive":
        qs = qs.filter(is_active=False)
    elif f["state"] != "all":
        qs = qs.filter(is_active=True)
    qs = qs.annotate(n_works=Count("work", distinct=True)).order_by("profile__role", "profile__taluka__name", "first_name")
    rows = []
    for u in qs:
        r = roles.role(u)
        if r == roles.TDO and u.profile.taluka:
            n = Work.objects.filter(village__taluka=u.profile.taluka).count()
            sub = User.objects.filter(profile__role=roles.TALATI, profile__taluka=u.profile.taluka, is_active=True).count()
            info = f"{n} sites · {sub} Talatis in taluka"
        elif r == roles.TALATI:
            info = f"{u.n_works} sites assigned"
        else:
            info = "whole district (read-only)" if r == roles.AUDIT else ""
        rows.append((u, info))
    return render(request, "core/users.html", {
        "rows": rows, "f": f, "creatable": [(r, ROLE_LABEL[r]) for r in roles.creatable_roles(request.user)],
        "talukas": _talukas_for(request.user), "all_talukas": Taluka.objects.all(), "active": "users",
        "is_tdo": roles.role(request.user) == roles.TDO, "my_taluka": roles.taluka(request.user),
        "role_choices": [(r, ROLE_LABEL[r]) for r in roles.creatable_roles(request.user)],
    })


@roles.dashboard_required
@roles.officer_required
@transaction.atomic
def user_create(request):
    if request.method != "POST":
        return redirect("users")
    try:
        d = _clean(request.user, request.POST, creating=True)
        u = User.objects.create_user(d["username"], email=d["email"], password=d["password"],
                                     first_name=d["first_name"], last_name=d["last_name"])
        Profile.objects.create(user=u, role=d["role"], taluka=d["taluka"], phone=d["phone"],
                               designation=d["designation"], created_by=request.user)
        AuditLog.log("user_created", request=request, detail=f"{u.username} · {d['role']}{' · ' + d['taluka'].name if d['taluka'] else ''}")
        notify.user_added(u, request.user)
        messages.success(request, f"Created {ROLE_LABEL[d['role']]} '{u.username}'. Share the username and password with them.")
        return redirect("user_edit", user_id=u.pk)
    except ValueError as e:
        messages.error(request, str(e))
        return redirect("users")


@roles.dashboard_required
@roles.officer_required
def user_edit(request, user_id):
    target = get_object_or_404(User.objects.select_related("profile__taluka"), pk=user_id)
    if not roles.can_manage_user(request.user, target):
        messages.error(request, "You can't manage this user.")
        return redirect("users")
    if not hasattr(target, "profile"):
        Profile.objects.create(user=target)
        target.refresh_from_db()
    action = request.POST.get("action") if request.method == "POST" else None
    try:
        if action == "save":
            d = _clean(request.user, request.POST, creating=False, target=target)
            old_t = target.profile.taluka
            new_name = request.POST.get("username", target.username).strip().lower()
            if new_name != target.username:
                if not new_name or not new_name.replace("_", "").replace(".", "").isalnum():
                    raise ValueError("Username: letters, numbers, _ or . only")
                if User.objects.filter(username=new_name).exclude(pk=target.pk).exists():
                    raise ValueError(f"Username '{new_name}' is already taken")
                AuditLog.log("username_changed", request=request, detail=f"{target.username} → {new_name}")
                target.username = new_name
            target.first_name, target.last_name, target.email = d["first_name"], d["last_name"], d["email"]
            target.save()
            p = target.profile
            p.role, p.taluka, p.phone, p.designation = d["role"], d["taluka"], d["phone"], d["designation"]
            p.save()
            moved = ""
            if old_t and p.taluka != old_t and p.role == roles.TALATI:
                n = Work.objects.filter(assigned_to=target).exclude(village__taluka=p.taluka).update(assigned_to=None)
                moved = f" · {n} sites in {old_t.name} unassigned" if n else ""
            AuditLog.log("user_updated", request=request, detail=f"{target.username} · {p.role}{' · ' + p.taluka.name if p.taluka else ''}{moved}")
            messages.success(request, f"Saved {target.username}{moved}")
        elif action == "password":
            pw = request.POST.get("new_password", "")
            if len(pw) < 6:
                raise ValueError("Password must be at least 6 characters")
            target.set_password(pw)
            target.save()
            AuditLog.log("user_password_reset", request=request, detail=target.username)
            messages.success(request, f"Password reset for {target.username}")
        elif action in ("deactivate", "activate"):
            target.is_active = action == "activate"
            target.save(update_fields=["is_active"])
            AuditLog.log(f"user_{action}d", request=request, detail=target.username)
            left = Work.objects.filter(assigned_to=target).exclude(status=Work.Status.CLOSED).count()
            messages.success(request, f"{target.username} {'activated' if target.is_active else 'deactivated — can no longer sign in'}"
                             + (f". {left} open sites are still assigned to them — move them below." if not target.is_active and left else ""))
        elif action == "move_works":
            to = roles.talatis_for(request.user, target.profile.taluka).filter(pk=request.POST.get("to")).exclude(pk=target.pk).first()
            ids = request.POST.getlist("work") or list(Work.objects.filter(assigned_to=target).values_list("pk", flat=True))
            qs = Work.objects.filter(assigned_to=target, pk__in=ids)
            if roles.role(request.user) == roles.TDO:
                qs = qs.filter(village__taluka=roles.taluka(request.user))
            moving = list(qs)
            n = qs.update(assigned_to=to)
            for w in moving:
                w.assigned_to = to
                notify.assigned(w, to, request.user, target)
            AuditLog.log("sites_reassigned", request=request, detail=f"{n} sites {target.username} → {to.username if to else '—'}")
            messages.success(request, f"{n} sites moved to {to.get_full_name() or to.username}" if to else f"{n} sites unassigned")
        if action:
            return redirect("user_edit", user_id=target.pk)
    except ValueError as e:
        messages.error(request, str(e))
    works = Work.objects.filter(assigned_to=target).select_related("village", "scheme").order_by("status", "work_id")
    return render(request, "core/user_edit.html", {
        "target": target, "p": target.profile, "works": works,
        "role_choices": [(r, ROLE_LABEL[r]) for r in roles.creatable_roles(request.user)],
        "talukas": _talukas_for(request.user), "is_tdo": roles.role(request.user) == roles.TDO,
        "other_talatis": roles.talatis_for(request.user, target.profile.taluka).exclude(pk=target.pk) if target.profile.taluka else [],
        "audit": AuditLog.objects.filter(Q(user=target) | Q(detail__contains=target.username)).order_by("-at")[:15],
        "active": "users",
    })
