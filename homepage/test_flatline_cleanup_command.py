from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from homepage.models import Device, Location, Temperature


class CleanupFlatlinesCommandTests(TestCase):
    def setUp(self):
        now = timezone.now()
        living_room = Location.objects.create(name="Living Room")
        office = Location.objects.create(name="Office")
        living_room_device = Device.objects.create(
            name="Living Room Sensor",
            location=living_room,
            device_type="manual",
        )
        office_device = Device.objects.create(
            name="Office Sensor",
            location=office,
            device_type="manual",
        )

        # Flatline run for Living Room (6 identical points)
        for index in range(6):
            Temperature.objects.create(
                device=living_room_device,
                temperature=21.5,
                humidity=47.0,
                timestamp=now + timedelta(minutes=index),
            )

        # Non-flatline sequence
        for index in range(3):
            Temperature.objects.create(
                device=office_device,
                temperature=22.0 + index,
                humidity=50.0 + index,
                timestamp=now + timedelta(minutes=100 + index),
            )

    def test_cleanup_flatlines_dry_run_does_not_delete(self):
        output = StringIO()
        before_count = Temperature.objects.count()

        call_command("cleanup_flatlines", stdout=output)

        after_count = Temperature.objects.count()
        self.assertEqual(before_count, after_count)

        rendered = output.getvalue()
        self.assertIn("Detected 1 flatline runs", rendered)
        self.assertIn("Dry-run only", rendered)

    def test_cleanup_flatlines_delete_keeps_first_record_by_default(self):
        output = StringIO()

        call_command("cleanup_flatlines", "--delete", stdout=output)

        # From a 6-row flatline run, default behavior keeps the first row.
        self.assertEqual(
            Temperature.objects.filter(device__location__name="Living Room").count(),
            1,
        )
        self.assertEqual(
            Temperature.objects.filter(device__location__name="Office").count(),
            3,
        )

        rendered = output.getvalue()
        self.assertIn("Deleted 5 flatline rows", rendered)

    def test_cleanup_flatlines_delete_full_runs(self):
        output = StringIO()

        call_command(
            "cleanup_flatlines", "--delete", "--delete-full-runs", stdout=output
        )

        self.assertEqual(
            Temperature.objects.filter(device__location__name="Living Room").count(),
            0,
        )
        self.assertEqual(
            Temperature.objects.filter(device__location__name="Office").count(),
            3,
        )

        rendered = output.getvalue()
        self.assertIn("Deleted 6 flatline rows", rendered)
