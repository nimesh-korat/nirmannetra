from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path, re_path

urlpatterns = [
    path("admin/", admin.site.urls),
    # redirect_authenticated_user: Back to the login page while signed in goes straight to your home page
    path("accounts/login/", auth_views.LoginView.as_view(template_name="core/login.html", redirect_authenticated_user=True), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("api/", include("core.api_urls")),
    path("", include("core.urls")),
]
# Uploaded photos: served by the app to signed-in users only (local disk or private S3 bucket such as Supabase Storage)
from core.views import media_file  # noqa: E402
urlpatterns += [re_path(r"^media/(?P<path>.+)$", media_file, name="media")]
