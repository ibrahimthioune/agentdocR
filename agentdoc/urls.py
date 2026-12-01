"""Routage principal du projet DocAgent."""

from django.contrib import admin
from django.urls import include, path

from documents.views import health_check

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("documents.urls")),
    path("api/health/", health_check, name="health-check"),
]
