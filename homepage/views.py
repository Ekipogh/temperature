import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from django.db import models
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.text import slugify

from homepage.models import Device, Location, Temperature

# Optional import for SwitchBot service
try:
    from services.switchbot_service import get_switchbot_service

    SWITCHBOT_AVAILABLE = True
except ImportError:
    SWITCHBOT_AVAILABLE = False

    get_switchbot_service = None


def get_latest_temperatures(locations):
    """Return the average latest reading for each device for each requested location."""
    latest_data = []
    for location in locations:
        devices = Device.objects.filter(location=location).order_by("name")
        latest_readings = []
        latest_timestamp = None

        for device in devices:
            latest = (
                Temperature.objects.filter(device=device).order_by("-timestamp").first()
            )
            if latest is None:
                continue

            latest_readings.append(latest)
            latest_timestamp = (
                latest.timestamp
                if latest_timestamp is None
                else max(latest_timestamp, latest.timestamp)
            )

        if not latest_readings:
            continue

        humidity_values = [
            reading.humidity
            for reading in latest_readings
            if reading.humidity is not None
        ]
        latest_data.append(
            {
                "pk": location.pk,
                "location": location,
                "location_name": location.name,
                "location_slug": slugify(location.name),
                "location_detail_path": f"/location/{location.pk}/{slugify(location.name)}/",
                "temperature": sum(reading.temperature for reading in latest_readings)
                / len(latest_readings),
                "humidity": (
                    sum(humidity_values) / len(humidity_values)
                    if humidity_values
                    else None
                ),
                "count": len(latest_readings),
                "timestamp": latest_timestamp,
                "icon": location.icon if location.icon else "map-marker-alt",
            }
        )

    return latest_data


def get_active_devices():
    """Get active devices with their configurations."""
    try:
        return Device.objects.filter(is_active=True)
    except Exception as e:
        print(f"Error fetching active devices: {e}")
        return []


def get_switchbot_devices():
    """Get active SwitchBot devices for temperature collection."""
    try:
        return (
            Device.objects.filter(
                is_active=True,
                device_type="switchbot",
            )
            .exclude(mac_address__isnull=True)
            .exclude(mac_address="")
        )
    except Exception as e:
        print(f"Error fetching SwitchBot devices: {e}")
        return Device.objects.none()


def get_or_create_location(location_name: str):
    normalized_name = location_name.strip()
    if not normalized_name:
        return None

    existing_location = Location.objects.filter(name__iexact=normalized_name).first()
    if existing_location:
        return existing_location

    return Location.objects.create(name=normalized_name)


def get_daemon_status():
    """Get the current status of the temperature daemon."""
    status_file = Path(
        os.getenv(
            "DAEMON_STATUS_FILE", Path(__file__).parent.parent / "daemon_status.json"
        )
    )

    default_status = {
        "running": False,
        "status": "unknown",
        "last_update": None,
        "error": "Status file not found",
        "switchbot_flatline_detected": None,
        "switchbot_hub_ping": None,
        "hub_connectivity": {
            "hub_ping": None,
            "api_connectivity": None,
            "overall_healthy": None,
            "last_check": None,
        },
    }

    def normalize_status_fields(status_data: dict) -> dict:
        """Ensure daemon status payload always exposes flatline and ping fields."""
        normalized_status = dict(status_data)

        connectivity = normalized_status.get("hub_connectivity")
        if not isinstance(connectivity, dict):
            connectivity = {}

        hub_ping = normalized_status.get("switchbot_hub_ping")
        if hub_ping is None:
            hub_ping = connectivity.get("hub_ping")

        api_connectivity = normalized_status.get("switchbot_api_connectivity")
        if api_connectivity is None:
            api_connectivity = connectivity.get("api_connectivity")

        overall_connectivity = normalized_status.get("switchbot_overall_connectivity")
        if overall_connectivity is None:
            overall_connectivity = connectivity.get("overall_healthy")

        connectivity_last_check = normalized_status.get(
            "switchbot_connectivity_last_check"
        )
        if connectivity_last_check is None:
            connectivity_last_check = connectivity.get("last_check")

        normalized_status.setdefault("switchbot_flatline_detected", None)
        normalized_status["switchbot_hub_ping"] = hub_ping
        normalized_status["switchbot_api_connectivity"] = api_connectivity
        normalized_status["switchbot_overall_connectivity"] = overall_connectivity
        normalized_status["switchbot_connectivity_last_check"] = connectivity_last_check

        normalized_status["hub_connectivity"] = {
            "hub_ping": hub_ping,
            "api_connectivity": api_connectivity,
            "overall_healthy": overall_connectivity,
            "last_check": connectivity_last_check,
        }

        return normalized_status

    try:
        if not status_file.exists():
            return default_status

        with open(status_file, "r", encoding="utf-8") as f:
            status_data = json.load(f)

        status_data = normalize_status_fields(status_data)

        # Check if the status is recent (within last 5 minutes)
        if status_data.get("last_update"):
            last_update = datetime.fromisoformat(status_data["last_update"])
            now = timezone.now()

            # Handle timezone-aware/naive datetime comparison
            if last_update.tzinfo is None:
                last_update = last_update.replace(tzinfo=now.tzinfo)
            elif now.tzinfo is None:
                now = now.replace(tzinfo=last_update.tzinfo)

            time_diff = (now - last_update).total_seconds()

            daemon_update_interval = status_data.get(
                "update_interval", 300
            )  # Default to 5 minutes if not set

            # Consider daemon stale if no update in <daemon_update_interval> minutes
            if time_diff > daemon_update_interval:
                status_data["running"] = False
                status_data["status"] = "stale"
                status_data["error"] = f"No update for {int(time_diff)} seconds"
            else:
                status_data["status"] = (
                    "active" if status_data.get("running", False) else "stopped"
                )
        else:
            status_data["status"] = "unknown"

        return status_data

    except json.JSONDecodeError as e:
        error_status = {
            "running": False,
            "status": "error",
            "error": f"Invalid status file format: {e}",
        }
        return normalize_status_fields(error_status)
    except Exception as e:
        error_status = {
            "running": False,
            "status": "error",
            "error": f"Error reading status: {e}",
        }
        return normalize_status_fields(error_status)


def get_host_service_status(status_env_var: str, default_filename: str) -> dict:
    status_file = Path(
        os.getenv(status_env_var, Path(__file__).parent.parent / default_filename)
    )
    if not status_file.exists():
        return {"status": "unknown", "last_update": None}

    try:
        with open(status_file, "r", encoding="utf-8") as f:
            status_data = json.load(f)
        return status_data
    except Exception:
        print(f"Error reading status file for {status_env_var}.")
        return {"status": "error", "last_update": None}


def get_govee_status() -> dict:
    return get_host_service_status("GOVEE_STATUS_FILE", "govee_status.json")


def get_ruuvi_status() -> dict:
    return get_host_service_status("RUUVI_STATUS_FILE", "ruuvi_status.json")


def fetch_new_data():
    """Fetch new temperature data from SwitchBot devices."""
    # Get active SwitchBot devices from our Device model
    devices = get_switchbot_devices()
    switchbot_service = None

    if SWITCHBOT_AVAILABLE and devices and get_switchbot_service:
        switchbot_service = get_switchbot_service()

    for device in devices:
        mac = device.mac_address
        if not mac:
            continue
        try:
            # Get device status which includes both temperature and humidity
            device_status = None
            if switchbot_service:
                device_status = switchbot_service.get_device_status(mac)
            if device_status is None:
                print(f"Could not retrieve data from device {mac}.")
                continue

            temperature = device_status.get("temperature")
            humidity = device_status.get("humidity")

            if temperature is None:
                print(f"No temperature data from device {mac}.")
                continue

            # Save to database
            temp_record = Temperature(
                timestamp=timezone.now(),
                device=device,
                temperature=temperature,
                humidity=humidity,
            )
            temp_record.save()
            print(
                f"Saved data for {device.location.name} / {device.name}: {temperature}°C, {humidity}%"
            )
        except Exception as e:
            print(f"Error fetching data from device {mac}: {e}")


def home(request):
    return render(request, "homepage/home.html", {})


def mobile_home(request):
    return render(request, "homepage/mobile_home.html", {})


def basic(request):
    temeperature_data = [
        {
            "location": latest["location_name"],
            "temperature": latest["temperature"],
            "timestamp": latest["timestamp"],
            "humidity": latest["humidity"],
        }
        for latest in get_latest_temperatures(Location.objects.all().order_by("name"))
    ]
    return render(
        request, "homepage/basic.html", {"temeperature_data": temeperature_data}
    )


def temeperature_data(request):
    """Get current temperature data for each location (most recent reading per location)"""
    # Check if this is a manual refresh request
    manual_refresh = request.GET.get("manual", "").lower() == "true"

    if manual_refresh:
        # Manual refresh: fetch new data from SwitchBot devices first
        try:
            fetch_new_data()
        except Exception as e:
            print(f"Error fetching new data from devices: {e}")
            # Continue with database data even if device fetch fails

    # Always return the latest data from database
    locations = Location.objects.all().order_by("name")
    current_data = [
        {
            "pk": latest["pk"],
            "timestamp": latest["timestamp"].isoformat(),
            "location": latest["location_name"],
            "location_slug": latest["location_slug"],
            "location_detail_path": latest["location_detail_path"],
            "temperature": latest["temperature"],
            "humidity": latest["humidity"],
            "device_count": latest["count"],
            "icon": latest["icon"],
        }
        for latest in get_latest_temperatures(locations)
    ]

    return JsonResponse(current_data, safe=False)


def historical_data(request):
    """Get historical temperature data grouped by device."""
    hours = int(request.GET.get("hours", 24))
    offset_multiplier = int(request.GET.get("offset", 0))
    if offset_multiplier < 0:
        return JsonResponse(
            {"error": "Negative offsets not supported. Can't look into the future :)"},
            status=400,
        )
    hours += offset_multiplier * hours
    since = timezone.now() - timedelta(hours=hours)

    readings = Temperature.objects.filter(timestamp__gte=since).select_related(
        "device", "device__location"
    )
    locations = Location.objects.all().order_by("name")
    if locations.exists():
        readings = readings.filter(device__location__in=locations)
    readings = readings.order_by("device__name", "device__location__name", "timestamp")

    readings_data = {}
    for reading in readings:
        series_name = reading.device.name
        if series_name not in readings_data:
            readings_data[series_name] = []

        readings_data[series_name].append(
            {
                "timestamp": reading.timestamp.isoformat(),
                "temperature": reading.temperature,
                "humidity": reading.humidity,
            }
        )

    return JsonResponse(readings_data, safe=False)


def device_colours(request):
    device_colours = Device.objects.filter(is_active=True).values("name", "colour")
    colour_mapping = {device["name"]: device["colour"] for device in device_colours}
    return JsonResponse(colour_mapping, safe=False)


def daemon_status(request):
    """Get the current status of the temperature daemon."""
    status = get_daemon_status()
    return JsonResponse(status, safe=False)


def govee_status(request):
    """Get the current status of the Govee service."""
    status = get_govee_status()
    return JsonResponse(status, safe=False)


def ruuvi_status(request):
    """Get the current status of the Ruuvi service."""
    status = get_ruuvi_status()
    return JsonResponse(status, safe=False)


def system_status(request):
    """Get comprehensive system status including daemon and recent data."""
    daemon_status_data = get_daemon_status()

    # Get recent temperature data count
    recent_cutoff = timezone.now() - timedelta(hours=1)
    recent_readings_count = Temperature.objects.filter(
        timestamp__gte=recent_cutoff
    ).count()

    # Get last reading timestamp
    last_reading = Temperature.objects.order_by("-timestamp").first()
    last_reading_time = last_reading.timestamp.isoformat() if last_reading else None

    # Get total readings count
    total_readings = Temperature.objects.count()

    system_status_data = {
        "daemon": daemon_status_data,
        "database": {
            "total_readings": total_readings,
            "recent_readings_count": recent_readings_count,
            "last_reading_time": last_reading_time,
            "database_size": Temperature.objects.count(),
        },
        "system": {
            "timestamp": timezone.now().isoformat(),
            "status": (
                "healthy"
                if daemon_status_data.get("running", False)
                and recent_readings_count > 0
                else "warning"
            ),
        },
    }

    return JsonResponse(system_status_data, safe=False)


def manage_devices(request):
    """Device management page for adding, editing, and removing devices."""
    if request.method == "POST":
        # Handle form submission for adding/editing devices
        action = request.POST.get("action")

        if action == "add":
            name = request.POST.get("name", "").strip()
            device_type = request.POST.get("device_type", "")
            mac_address = request.POST.get("mac_address", "").strip()
            location_name = request.POST.get("location", "").strip()
            location = get_or_create_location(location_name) if location_name else None
            colour = request.POST.get("colour", "").strip()

            if name and device_type and location:
                try:
                    Device.objects.create(
                        name=name,
                        device_type=device_type,
                        mac_address=mac_address if mac_address else None,
                        location=location,
                        colour=colour if colour else None,
                        is_active=True,
                    )
                    message = f"Device '{name}' added successfully!"
                    message_type = "success"
                except Exception as e:
                    message = f"Error adding device: {str(e)}"
                    message_type = "error"
            else:
                message = "Please fill in all required fields."
                message_type = "error"

        elif action == "delete":
            device_id = request.POST.get("device_id")
            if device_id:
                try:
                    device = Device.objects.get(id=device_id)
                    device_name = device.name
                    device.delete()
                    message = f"Device '{device_name}' deleted successfully!"
                    message_type = "success"
                except Device.DoesNotExist:
                    message = "Device not found."
                    message_type = "error"
                except Exception as e:
                    message = f"Error deleting device: {str(e)}"
                    message_type = "error"
            else:
                message = "No device selected for deletion."
                message_type = "error"

        elif action == "toggle":
            device_id = request.POST.get("device_id")
            if device_id:
                try:
                    device = Device.objects.get(id=device_id)
                    device.is_active = not device.is_active
                    device.save()
                    status = "activated" if device.is_active else "deactivated"
                    message = f"Device '{device.name}' {status} successfully!"
                    message_type = "success"
                except Device.DoesNotExist:
                    message = "Device not found."
                    message_type = "error"
                except Exception as e:
                    message = f"Error updating device: {str(e)}"
                    message_type = "error"
            else:
                message = "No device selected."
                message_type = "error"

        elif action == "edit":
            device_id = request.POST.get("device_id")
            if device_id:
                try:
                    device = Device.objects.get(id=device_id)
                    name = request.POST.get("name", "").strip()
                    device_type = request.POST.get("device_type", "")
                    mac_address = request.POST.get("mac_address", "").strip()
                    colour = request.POST.get("colour", "").strip()
                    location_name = request.POST.get("location", "").strip()
                    location = (
                        get_or_create_location(location_name) if location_name else None
                    )
                    colour = request.POST.get("colour", "").strip()

                    if name and device_type and location:
                        # Store the original name for the success message
                        original_name = device.name

                        # Update the device fields
                        device.name = name
                        device.device_type = device_type
                        device.mac_address = mac_address if mac_address else None
                        device.colour = colour if colour else None
                        device.location = location
                        device.colour = colour if colour else None
                        device.save()

                        message = f"Device '{original_name}' updated successfully!"
                        message_type = "success"
                    else:
                        message = "Please fill in all required fields."
                        message_type = "error"
                except Device.DoesNotExist:
                    message = "Device not found."
                    message_type = "error"
                except Exception as e:
                    message = f"Error updating device: {str(e)}"
                    message_type = "error"
            else:
                message = "No device selected for editing."
                message_type = "error"

        # Redirect to avoid re-submission on refresh
        from django.contrib import messages

        if message_type == "success":
            messages.success(request, message)
        else:
            messages.error(request, message)

        from django.shortcuts import redirect

        return redirect("manage_devices")

    # GET request - display the management page
    devices = Device.objects.all().order_by("location", "name")
    locations = Location.objects.all().order_by("name")

    context = {
        "devices": devices,
        "device_types": Device.DEVICE_TYPES,
        "locations": locations,
    }

    return render(request, "homepage/manage_devices.html", context)
