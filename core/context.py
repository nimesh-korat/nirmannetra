from . import roles
from .models import Notification, Submission, Work


def globals(request):
    u = request.user
    if not u.is_authenticated:
        return {}
    works = roles.scope_works(Work.objects.all(), u)
    t = roles.taluka(u) if roles.role(u) == roles.TDO else None
    return {
        "nav_role": roles.role_label(u),
        "nav_taluka": t.name if t else "",
        "nav_can_manage": bool(roles.creatable_roles(u)),
        "nav_review": Submission.objects.filter(work__in=works, status="pending").count(),
        "nav_unread": Notification.objects.filter(user=u, read_at=None).count(),
        "nav_notes": Notification.objects.filter(user=u).select_related("work")[:8],
    }
