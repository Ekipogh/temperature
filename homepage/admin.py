from django.contrib import admin

from .models import Device, Location, Temperature


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display = ("name", "icon", "device_count")
    search_fields = ("name",)
    ordering = ("name",)

    def device_count(self, obj):
        return obj.devices.count()

    device_count.short_description = "Devices"


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ("name", "location", "device_type", "is_active", "created_at")
    list_filter = ("device_type", "is_active", "location", "created_at")
    search_fields = ("name", "mac_address", "location__name")
    ordering = ("location", "name")

    fieldsets = (
        (
            "Basic Info",
            {"fields": ("name", "location", "device_type", "is_active", "colour")},
        ),
        ("Hardware", {"fields": ("mac_address",)}),
        ("Timestamps", {"fields": ("created_at",), "classes": ("collapse",)}),
    )
    readonly_fields = ("created_at",)


@admin.register(Temperature)
class TemperatureAdmin(admin.ModelAdmin):
    list_display = ("device", "get_location", "temperature", "humidity", "timestamp")
    list_filter = ("device__location", "device", "timestamp")
    search_fields = ("device__name", "device__location__name")
    ordering = ("-timestamp",)
    readonly_fields = ("timestamp",)

    # Group fields in the edit form
    fieldsets = (
        ("Device", {"fields": ("device",)}),
        ("Measurements", {"fields": ("temperature", "humidity")}),
        ("Timestamp", {"fields": ("timestamp",), "classes": ("collapse",)}),
    )

    def get_location(self, obj):
        return obj.location

    get_location.short_description = "Location"
    get_location.admin_order_field = "device__location__name"

    # Customize the list display
    def get_queryset(self, request):
        return super().get_queryset(request).select_related("device__location")

    # Add custom actions
    actions = ["export_to_csv"]

    def export_to_csv(self, request, queryset):
        import csv

        from django.http import HttpResponse

        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="temperature_data.csv"'

        writer = csv.writer(response)
        writer.writerow(
            ["Device", "Location", "Temperature (°C)", "Humidity (%)", "Timestamp"]
        )

        for temp in queryset.select_related("device__location"):
            writer.writerow(
                [
                    temp.device.name,
                    temp.location,
                    temp.temperature,
                    temp.humidity or "",
                    temp.timestamp,
                ]
            )

        return response

    export_to_csv.short_description = "Export selected temperatures to CSV"


# Customize admin site headers
admin.site.site_header = "Temperature Monitoring Admin"
admin.site.site_title = "Temperature Admin"
admin.site.index_title = "Welcome to Temperature Monitoring Administration"
