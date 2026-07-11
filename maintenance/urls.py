from django.urls import path

from . import views

urlpatterns = [
    path("", views.maintenance, name="maintenance"),
    path("clean/", views.clean_proposals, name="clean_proposals"),
]
