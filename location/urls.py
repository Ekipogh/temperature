from django.urls import path

from . import views

urlpatterns = [
    path(
        "<int:location_id>/<slug:location_slug>/",
        views.location_detail,
        name="location_detail",
    ),
]
