"""Role-based access.

  ADMIN  (Django superuser) — everything
  DDO    — whole district: all data; creates/manages TDOs, Talatis, Audit users; adds & edits sites anywhere
  TDO    — own taluka only: dashboard data of that taluka; creates/manages the taluka's Talatis;
           adds sites in the taluka and assigns them to its Talatis; reviews flags
  TALATI — field app only; sees ONLY the sites assigned to them
  AUDIT  — read-only dashboard of the whole district
"""
from functools import wraps

from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

ADMIN, DDO, TDO, TALATI, AUDIT = "ADMIN", "DDO", "TDO", "TALATI", "AUDIT"


def profile(user):
    if not user.is_authenticated:
        return None
    try:
        return user.profile
    except Exception:  # RelatedObjectDoesNotExist
        return None


def role(user):
    if not user.is_authenticated:
        return None
    if user.is_superuser:
        return ADMIN
    p = profile(user)
    return p.role if p else TALATI


def taluka(user):
    p = profile(user)
    return p.taluka if p else None


def role_label(user):
    return {ADMIN: "Admin", DDO: "DDO", TDO: "TDO", TALATI: "Talati", AUDIT: "Audit"}.get(role(user), "")


def is_district(user):  # sees all talukas
    return role(user) in (ADMIN, DDO, AUDIT)


def is_officer(user):  # can review flags, add sites, manage users
    return role(user) in (ADMIN, DDO, TDO)


def can_view_dashboard(user):
    return role(user) in (ADMIN, DDO, TDO, AUDIT)


def is_field(user):
    return role(user) == TALATI


def officer_talukas(user):
    """None = all talukas; otherwise list of taluka names the user may see."""
    if is_district(user):
        return None
    t = taluka(user)
    return [t.name] if t else []


def scope_works(qs, user):
    """Works a user may see. DDO/Audit/Admin: all · TDO: own taluka · Talati: only works assigned to them."""
    r = role(user)
    if r in (ADMIN, DDO, AUDIT):
        return qs
    if r == TDO:
        t = taluka(user)
        return qs.filter(village__taluka=t) if t else qs.none()
    return qs.filter(assigned_to=user)


def can_access_work(user, work):
    return scope_works(type(work).objects.filter(pk=work.pk), user).exists()


def can_edit_work(user, work):
    r = role(user)
    if r in (ADMIN, DDO):
        return True
    return r == TDO and taluka(user) is not None and work.village.taluka_id == taluka(user).id


# ---------------------------------------------------------------- user management

def creatable_roles(user):
    r = role(user)
    if r in (ADMIN, DDO):
        return [TDO, TALATI, AUDIT]
    if r == TDO:
        return [TALATI]
    return []


def can_manage_user(actor, target):
    """DDO manages TDOs, Talatis and Audit users (not other DDOs/admins). TDO manages Talatis of their own taluka."""
    if actor.pk == target.pk or target.is_superuser:
        return False
    a, t = role(actor), role(target)
    if a == ADMIN:
        return True
    if a == DDO:
        return t in (TDO, TALATI, AUDIT)
    if a == TDO:
        return t == TALATI and taluka(target) is not None and taluka(actor) is not None and taluka(target).id == taluka(actor).id
    return False


def manageable_users(actor, qs):
    a = role(actor)
    if a == ADMIN:
        return qs.exclude(pk=actor.pk)
    if a == DDO:
        return qs.filter(profile__role__in=[TDO, TALATI, AUDIT], is_superuser=False)
    if a == TDO:
        return qs.filter(profile__role=TALATI, profile__taluka=taluka(actor), is_superuser=False)
    return qs.none()


def talatis_for(actor, taluka_obj=None):
    """Talatis a user may assign works to (optionally limited to one taluka)."""
    from django.contrib.auth.models import User
    qs = User.objects.filter(profile__role=TALATI, is_active=True).select_related("profile__taluka")
    if role(actor) == TDO:
        qs = qs.filter(profile__taluka=taluka(actor))
    elif not is_officer(actor):
        return qs.none()
    if taluka_obj is not None:
        qs = qs.filter(profile__taluka=taluka_obj)
    return qs.order_by("profile__taluka__name", "first_name", "username")


# ---------------------------------------------------------------- decorators

def officer_required(view):
    @wraps(view)
    def inner(request, *a, **kw):
        if not is_officer(request.user):
            raise PermissionDenied("Officer role required")
        return view(request, *a, **kw)
    return inner


def dashboard_required(view):
    @wraps(view)
    def inner(request, *a, **kw):
        if not request.user.is_authenticated:
            from django.contrib.auth.views import redirect_to_login
            return redirect_to_login(request.get_full_path())
        if not can_view_dashboard(request.user):
            return redirect("field_app")
        return view(request, *a, **kw)
    return inner
