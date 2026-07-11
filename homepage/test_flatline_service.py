from datetime import timedelta

from django.test import SimpleTestCase
from django.utils import timezone

from homepage.services.flatlines import find_flatline_runs


class FlatlineDetectionTests(SimpleTestCase):
    def make_records(self, values, location="Office"):
        start = timezone.now()
        return [
            {
                "id": index + 1,
                "location_name": location,
                "timestamp": start + timedelta(minutes=index),
                "temperature": temperature,
                "humidity": humidity,
            }
            for index, (temperature, humidity) in enumerate(values)
        ]

    def test_detects_run_and_keeps_first_reading_by_default(self):
        records = self.make_records([(21.5, 47.0)] * 5)

        runs = find_flatline_runs(records)

        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].count, 5)
        self.assertEqual(runs[0].delete_ids, [2, 3, 4, 5])

    def test_tolerance_and_null_humidity_are_supported(self):
        records = self.make_records([(20.0, None), (20.05, None), (20.1, None)])

        runs = find_flatline_runs(records, min_run_length=3, tolerance=0.1)

        self.assertEqual(len(runs), 1)

    def test_location_change_ends_current_run(self):
        records = self.make_records([(20.0, 40.0)] * 2, "Office")
        records += self.make_records([(20.0, 40.0)] * 2, "Kitchen")

        runs = find_flatline_runs(records, min_run_length=3)

        self.assertEqual(runs, [])

    def test_device_change_ends_run_even_in_same_location(self):
        records = self.make_records([(20.0, 40.0)] * 2)
        for record in records:
            record["device_id"] = 1
        second_device = self.make_records([(20.0, 40.0)] * 2)
        for record in second_device:
            record["device_id"] = 2

        runs = find_flatline_runs(records + second_device, min_run_length=3)

        self.assertEqual(runs, [])

    def test_rejects_invalid_detection_options(self):
        with self.assertRaises(ValueError):
            find_flatline_runs([], min_run_length=1)
        with self.assertRaises(ValueError):
            find_flatline_runs([], tolerance=-0.1)
