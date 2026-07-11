from urllib.parse import urlencode

from django.contrib import messages
from django.core import signing
from django.db import models, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from homepage.models import Device, Temperature
from homepage.services.flatlines import find_flatline_runs

PROPOSAL_SALT = "maintenance.reading-proposal"


def _day_window(request):
    try:
        start_days = max(
            1, int(request.GET.get("start_days", request.POST.get("start_days", 30)))
        )
        end_days = max(
            0, int(request.GET.get("end_days", request.POST.get("end_days", 0)))
        )
    except (TypeError, ValueError):
        start_days, end_days = 30, 0
    if start_days < end_days:
        end_days = start_days
    return start_days, end_days


def _proposal_token(payload):
    return signing.dumps(payload, salt=PROPOSAL_SALT, compress=True)


def _scan_readings(start_date, end_date):
    devices = list(
        Device.objects.select_related("location").order_by("location", "name")
    )
    readings_by_device = {device.id: [] for device in devices}
    readings = (
        Temperature.objects.filter(
            timestamp__gte=start_date,
            timestamp__lte=end_date,
            device_id__in=readings_by_device,
        )
        .annotate(
            location_name=models.F("device__location__name"),
            device_name=models.F("device__name"),
        )
        .values(
            "id",
            "device_id",
            "device_name",
            "location_name",
            "timestamp",
            "temperature",
            "humidity",
        )
        .order_by("device_id", "timestamp", "id")
        .iterator(chunk_size=2000)
    )
    for reading in readings:
        readings_by_device[reading["device_id"]].append(reading)

    proposals = []
    flatlines_by_device = {}
    zero_groups = []
    for device in devices:
        device_readings = readings_by_device[device.id]
        current_zeros = []
        for reading in device_readings + [None]:
            if reading and reading["temperature"] == 0.0 and reading["humidity"] == 0.0:
                current_zeros.append(reading)
                continue
            if current_zeros:
                payload = {
                    "kind": "zero",
                    "device_id": device.id,
                    "start": current_zeros[0]["timestamp"].isoformat(),
                    "end": current_zeros[-1]["timestamp"].isoformat(),
                    "count": len(current_zeros),
                }
                proposal = {
                    **payload,
                    "device": device,
                    "start_timestamp": current_zeros[0]["timestamp"],
                    "end_timestamp": current_zeros[-1]["timestamp"],
                    "delete_ids": [item["id"] for item in current_zeros],
                    "token": _proposal_token(payload),
                }
                zero_groups.append(proposal)
                proposals.append(proposal)
                current_zeros = []

        runs = []
        for run in find_flatline_runs(device_readings):
            # Zero streaks already have a proposal that removes the whole garbage run.
            if run.temperature == 0.0 and run.humidity == 0.0:
                continue
            payload = {
                "kind": "flatline",
                "device_id": device.id,
                "start": run.start_timestamp.isoformat(),
                "end": run.end_timestamp.isoformat(),
                "count": run.count,
            }
            proposal = {
                "run": run,
                "token": _proposal_token(payload),
                "delete_ids": run.delete_ids,
            }
            runs.append(proposal)
            proposals.append(proposal)
        flatlines_by_device[device] = runs
    return zero_groups, flatlines_by_device, proposals


def maintenance(request):
    start_days, end_days = _day_window(request)
    window_size = max(1, start_days - end_days)
    now = timezone.now()
    start_date = now - timezone.timedelta(days=start_days)
    end_date = now - timezone.timedelta(days=end_days)
    zero_groups, flatlines, _ = _scan_readings(start_date, end_date)
    flatline_run_count = sum(len(runs) for runs in flatlines.values())
    return render(
        request,
        "maintenance/maintenance.html",
        {
            "zero_readings_list": zero_groups,
            "zero_reading_count": sum(
                len(group["delete_ids"]) for group in zero_groups
            ),
            "flat_line_readings_list": flatlines,
            "flatline_run_count": flatline_run_count,
            "start_days": start_days,
            "end_days": end_days,
            "start_date": start_date,
            "end_date": end_date,
            "newer_start_days": max(1, start_days - window_size),
            "newer_end_days": max(0, end_days - window_size),
            "older_start_days": start_days + window_size,
            "older_end_days": end_days + window_size,
        },
    )


@require_POST
def clean_proposals(request):
    start_days, end_days = _day_window(request)
    selected = set(request.POST.getlist("proposals"))
    if not selected:
        messages.warning(request, "Select at least one cleanup proposal.")
    else:
        now = timezone.now()
        _, _, current = _scan_readings(
            now - timezone.timedelta(days=start_days),
            now - timezone.timedelta(days=end_days),
        )
        current_by_token = {proposal["token"]: proposal for proposal in current}
        valid = [
            current_by_token[token] for token in selected if token in current_by_token
        ]
        stale_count = len(selected) - len(valid)
        ids = {
            reading_id for proposal in valid for reading_id in proposal["delete_ids"]
        }
        with transaction.atomic():
            deleted_count, _ = Temperature.objects.filter(id__in=ids).delete()
        if deleted_count:
            messages.success(
                request, f"Successfully deleted {deleted_count} garbage readings."
            )
        if stale_count:
            messages.warning(
                request, f"Skipped {stale_count} stale or invalid proposals."
            )

    query = urlencode({"start_days": start_days, "end_days": end_days})
    return redirect(f"{reverse('maintenance')}?{query}")
