from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import User

from . import models as m


@admin.register(m.Work)
class WorkAdmin(admin.ModelAdmin):
    list_display = ("work_id", "title", "scheme", "village", "reported_stage", "ai_stage", "status", "risk_score")
    list_filter = ("scheme", "village__taluka", "status", "reported_stage")
    search_fields = ("work_id", "title", "village__name")


@admin.register(m.Photo)
class PhotoAdmin(admin.ModelAdmin):
    list_display = ("id", "work", "reported_stage", "captured_at", "uploaded_at", "lat", "lng")
    list_filter = ("reported_stage",)


@admin.register(m.Verification)
class VerificationAdmin(admin.ModelAdmin):
    list_display = ("photo", "confidence", "decision", "ai_stage", "location_ok", "time_ok", "reuse_ok", "quality_ok", "stage_ok")
    list_filter = ("decision",)


@admin.register(m.AuditLog)
class AuditAdmin(admin.ModelAdmin):
    list_display = ("at", "event", "work", "user", "detail")
    list_filter = ("event",)

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


for model in (m.Taluka, m.Village, m.Scheme, m.OfficerAction, m.Submission, m.Notification):
    admin.site.register(model)


class ProfileInline(admin.StackedInline):
    model = m.Profile
    fk_name = "user"
    can_delete = False


class UserAdmin(BaseUserAdmin):
    inlines = [ProfileInline]
    list_display = ("username", "first_name", "last_name", "is_active", "role", "taluka")

    def role(self, u):
        return getattr(getattr(u, "profile", None), "role", "")

    def taluka(self, u):
        p = getattr(u, "profile", None)
        return p.taluka.name if p and p.taluka else ""


admin.site.unregister(User)
admin.site.register(User, UserAdmin)
