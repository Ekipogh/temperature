from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from homepage.models import Device, Location, Temperature


class MaintenanceViewTests(TestCase):
    def setUp(self):
        location = Location.objects.create(name="Office")
        self.device = Device.objects.create(
            name="Office Sensor", location=location, device_type="manual"
        )

    def test_readings_are_loaded_with_two_queries(self):
        timestamp = timezone.now() - timedelta(minutes=5)
        for index in range(5):
            Temperature.objects.create(
                device=self.device,
                timestamp=timestamp + timedelta(minutes=index),
                temperature=21.0,
                humidity=45.0,
            )

        with self.assertNumQueries(2):
            response = self.client.get(reverse("maintenance"))

        self.assertEqual(response.status_code, 200)
        flatlines = response.context["flat_line_readings_list"][self.device]
        self.assertEqual(len(flatlines), 1)

    def test_zero_readings_are_derived_from_filtered_readings(self):
        Temperature.objects.create(
            device=self.device,
            timestamp=timezone.now(),
            temperature=0.0,
            humidity=0.0,
        )

        response = self.client.get(reverse("maintenance"))

        zero_readings = response.context["zero_readings_list"]
        self.assertEqual(zero_readings[0]["delete_ids"], [1])

    def test_invalid_day_window_falls_back_to_default(self):
        response = self.client.get(
            reverse("maintenance"),
            {"start_days": "invalid", "end_days": "invalid"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["start_days"], 30)
        self.assertEqual(response.context["end_days"], 0)

    def test_older_window_navigation_values(self):
        response = self.client.get(
            reverse("maintenance"), {"start_days": 60, "end_days": 30}
        )

        self.assertEqual(response.context["newer_start_days"], 30)
        self.assertEqual(response.context["newer_end_days"], 0)
        self.assertEqual(response.context["older_start_days"], 90)
        self.assertEqual(response.context["older_end_days"], 60)

    def test_selected_proposal_is_revalidated_and_deleted(self):
        reading = Temperature.objects.create(device=self.device, timestamp=timezone.now(), temperature=0.0, humidity=0.0)
        page = self.client.get(reverse("maintenance"))
        token = page.context["zero_readings_list"][0]["token"]

        response = self.client.post(
            reverse("clean_proposals"),
            {"start_days": 30, "end_days": 0, "proposals": token},
            follow=True,
        )

        self.assertFalse(Temperature.objects.filter(id=reading.id).exists())
        self.assertContains(response, "Successfully deleted 1 garbage readings.")

    def test_tampered_proposal_does_not_delete(self):
        reading = Temperature.objects.create(device=self.device, timestamp=timezone.now(), temperature=0.0, humidity=0.0)

        response = self.client.post(
            reverse("clean_proposals"),
            {"start_days": 30, "end_days": 0, "proposals": "tampered"},
            follow=True,
        )

        self.assertTrue(Temperature.objects.filter(id=reading.id).exists())
        self.assertContains(response, "Skipped 1 stale or invalid proposals.")

    def test_cleanup_rejects_get_requests(self):
        response = self.client.get(reverse("clean_proposals"))

        self.assertEqual(response.status_code, 405)

    def test_zero_flatline_is_only_proposed_as_zero_garbage(self):
        start = timezone.now() - timedelta(minutes=5)
        for index in range(5):
            Temperature.objects.create(device=self.device, timestamp=start + timedelta(minutes=index), temperature=0.0, humidity=0.0)

        response = self.client.get(reverse("maintenance"))

        self.assertEqual(len(response.context["zero_readings_list"]), 1)
        self.assertEqual(response.context["flatline_run_count"], 0)

# Create your tests here.
