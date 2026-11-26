from django.urls import path
from django.views.generic import RedirectView

from . import user_views, views

urlpatterns = [
    path("", views.home, name="home"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("review/", views.review_queue, name="review_queue"),
    path("review/<int:sub_id>/", views.review_detail, name="review_detail"),
    path("map/", views.site_map, name="site_map"),
    path("map/data.json", views.map_data, name="map_data"),
    path("works/", views.works_register, name="works"),
    path("works/new/", views.work_create, name="work_create"),
    path("works/village/new/", views.village_create, name="village_create"),
    path("works/<str:work_id>/", views.work_detail, name="work_detail"),
    path("works/<str:work_id>/edit/", views.work_edit, name="work_edit"),
    path("works/<str:work_id>/assign/", views.work_assign, name="work_assign"),
    path("users/", user_views.users_list, name="users"),
    path("users/new/", user_views.user_create, name="user_create"),
    path("users/<int:user_id>/", user_views.user_edit, name="user_edit"),
    path("profile/", views.profile, name="profile"),
    path("notifications/", views.notifications_page, name="notifications"),
    path("notifications/<int:nid>/", views.notification_open, name="notification_open"),
    path("audit/", views.audit, name="audit"),
    path("reports/", views.reports, name="reports"),
    path("reports/<str:kind>.csv", views.export_csv, name="export_csv"),
    path("field/", views.field_app, name="field_app"),
    path("sw.js", views.service_worker, name="sw"),
    path("favicon.ico", RedirectView.as_view(url="/static/field/icon.svg", permanent=True)),
    path("manifest.webmanifest", views.manifest, name="manifest"),
    # old links
    path("flagged/", RedirectView.as_view(pattern_name="review_queue")),
]
