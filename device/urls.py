from django.urls import path

from . import views

urlpatterns = [
    path("<str:location_name>/", views.location_detail, name="location_detail"),
]
