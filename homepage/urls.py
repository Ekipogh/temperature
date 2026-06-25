from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("mobile/", views.mobile_home, name="mobile_home"),
    path("basic/", views.basic, name="basic"),
    path("manage/", views.manage_devices, name="manage_devices"),
    path("api/temperature/", views.temeperature_data, name="temperature_data"),
    path("api/historical/", views.historical_data, name="historical_data"),
    path("api/daemon/status/", views.daemon_status, name="daemon_status"),
    path("api/system/status/", views.system_status, name="system_status"),
    path("api/govee/status/", views.govee_status, name="govee_status"),
    path("api/ruuvi/status/", views.ruuvi_status, name="ruuvi_status"),
    path("api/device/colours/", views.device_colours, name="device_colours"),
]
