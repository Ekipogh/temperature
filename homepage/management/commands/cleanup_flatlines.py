from itertools import islice
from typing import Dict, Iterable, List, Optional

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from homepage.models import Temperature
from homepage.services.flatlines import find_flatline_runs


def _chunked(items: List[int], size: int) -> Iterable[List[int]]:
    """Yield fixed-size chunks to keep delete queries manageable."""
    iterator = iter(items)
    while True:
        chunk = list(islice(iterator, size))
        if not chunk:
            break
        yield chunk


class Command(BaseCommand):
    help = (
        "Detect and optionally delete flatline runs where consecutive readings "
        "repeat the same temperature/humidity values."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--min-run-length",
            type=int,
            default=5,
            help="Minimum consecutive identical readings to qualify as a flatline (default: 5)",
        )
        parser.add_argument(
            "--tolerance",
            type=float,
            default=0.0,
            help=(
                "Allowed absolute difference when comparing temperature/humidity "
                "values (default: 0.0)"
            ),
        )
        parser.add_argument(
            "--location",
            action="append",
            dest="locations",
            help="Limit cleanup to one or more locations (repeat flag for multiple)",
        )
        parser.add_argument(
            "--since",
            type=str,
            help="Only inspect readings at or after this ISO datetime",
        )
        parser.add_argument(
            "--until",
            type=str,
            help="Only inspect readings at or before this ISO datetime",
        )
        parser.add_argument(
            "--delete",
            action="store_true",
            help="Actually delete detected flatline readings (default is dry-run)",
        )
        parser.add_argument(
            "--delete-full-runs",
            action="store_true",
            help="Delete all rows in each flatline run (default keeps first row)",
        )

    def handle(self, *args, **options):
        min_run_length = options["min_run_length"]
        tolerance = options["tolerance"]
        locations = options.get("locations")
        since_dt = self._parse_datetime_option(options.get("since"), "since")
        until_dt = self._parse_datetime_option(options.get("until"), "until")
        apply_delete = options["delete"]
        delete_full_runs = options["delete_full_runs"]

        if min_run_length < 2:
            raise CommandError("--min-run-length must be at least 2")
        if tolerance < 0:
            raise CommandError("--tolerance must be >= 0")
        if since_dt and until_dt and since_dt > until_dt:
            raise CommandError("--since must be earlier than or equal to --until")

        queryset = Temperature.objects.annotate(
            location_name=F("device__location__name")
        ).order_by("device_id", "timestamp", "id")
        if locations:
            queryset = queryset.filter(location_name__in=locations)
        if since_dt:
            queryset = queryset.filter(timestamp__gte=since_dt)
        if until_dt:
            queryset = queryset.filter(timestamp__lte=until_dt)

        records = queryset.values(
            "id", "device_id", "location_name", "timestamp", "temperature", "humidity"
        ).iterator(chunk_size=2000)

        runs = find_flatline_runs(
            records,
            min_run_length=min_run_length,
            tolerance=tolerance,
            delete_full_runs=delete_full_runs,
        )

        total_runs = len(runs)
        ids_to_delete = [record_id for run in runs for record_id in run.delete_ids]
        total_delete_rows = len(ids_to_delete)

        if total_runs == 0:
            self.stdout.write(self.style.SUCCESS("No flatline runs detected."))
            return

        self.stdout.write(
            f"Detected {total_runs} flatline runs; {total_delete_rows} rows marked for deletion."
        )

        summary_by_location: Dict[str, Dict[str, int]] = {}
        for run in runs:
            bucket = summary_by_location.setdefault(
                run.location, {"runs": 0, "rows": 0, "delete_rows": 0}
            )
            bucket["runs"] += 1
            bucket["rows"] += run.count
            bucket["delete_rows"] += len(run.delete_ids)

        self.stdout.write("Per-location summary:")
        for location in sorted(summary_by_location.keys()):
            info = summary_by_location[location]
            self.stdout.write(
                f"  {location}: {info['runs']} runs, {info['rows']} rows, "
                f"{info['delete_rows']} rows to delete"
            )

        self.stdout.write("Sample runs:")
        for run in runs[:10]:
            humidity_text = "null" if run.humidity is None else f"{run.humidity:.2f}"
            self.stdout.write(
                "  "
                f"{run.location} | {run.start_timestamp} -> {run.end_timestamp} | "
                f"{run.count} rows | temp={run.temperature:.2f}, humidity={humidity_text}"
            )
        if total_runs > 10:
            self.stdout.write(f"  ... {total_runs - 10} more runs omitted")

        if not apply_delete:
            self.stdout.write(
                self.style.WARNING(
                    "Dry-run only. Re-run with --delete to apply cleanup."
                )
            )
            return

        if total_delete_rows == 0:
            self.stdout.write(
                self.style.WARNING(
                    "Nothing to delete after applying keep-first/full-run policy."
                )
            )
            return

        deleted_count = 0
        with transaction.atomic():
            for chunk in _chunked(ids_to_delete, 500):
                deleted, _ = Temperature.objects.filter(id__in=chunk).delete()
                deleted_count += deleted

        self.stdout.write(
            self.style.SUCCESS(
                f"Deleted {deleted_count} flatline rows from homepage_temperature."
            )
        )

    def _parse_datetime_option(
        self, value: Optional[str], option_name: str
    ) -> Optional[timezone.datetime]:
        if not value:
            return None

        parsed = parse_datetime(value)
        if parsed is None:
            raise CommandError(
                f"Invalid --{option_name} value '{value}'. Use ISO datetime format."
            )

        if timezone.is_naive(parsed):
            parsed = timezone.make_aware(parsed, timezone.get_current_timezone())

        return parsed

