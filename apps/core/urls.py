"""URL routing for core dashboard and health endpoints."""

from django.urls import path

from . import views

app_name = "core"

urlpatterns = [
    path("", views.dashboard_view, name="dashboard"),
    path("health/", views.health_check, name="health_check"),
]
