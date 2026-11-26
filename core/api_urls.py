from django.urls import path

from . import api

urlpatterns = [
    path("works/", api.works, name="api_works"),
    path("submissions/", api.submit_set, name="api_submit"),
    path("submissions/<int:sub_id>/review/", api.review, name="api_review"),
    path("history/", api.history, name="api_history"),
    path("notifications/", api.notifications, name="api_notifications"),
    path("notifications/read/", api.notifications_read, name="api_notifications_read"),
    path("stats/", api.stats, name="api_stats"),
]
