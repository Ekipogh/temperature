"""
Test file for device detail functionality
"""
import os
import sys
import django

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'temperature.settings')
django.setup()

from django.test import TestCase, Client
from homepage.models import Device, Location, Temperature
from django.utils import timezone
from datetime import timedelta


def ensure_location(name):
    location, _ = Location.objects.get_or_create(name=name)
    return location


def create_device(name, location_name, mac_address=None):
    return Device.objects.create(
        name=name,
        location=ensure_location(location_name),
        device_type="manual" if mac_address is None else "switchbot",
        mac_address=mac_address,
        is_active=True,
    )


class DeviceDetailTests(TestCase):
    def setUp(self):
        """Create test data for device detail tests."""
        self.client = Client()
        self.location = ensure_location("Garden Shed")
        device = create_device("Garden Shed Sensor", "Garden Shed")

        # Create test temperature data
        base_time = timezone.now()
        for i in range(10):
            Temperature.objects.create(
                device=device,
                temperature=20.0 + i,
                humidity=50.0 + i,
                timestamp=base_time - timedelta(hours=i)
            )

    def test_device_detail_view_loads(self):
        """Test that device detail view loads successfully."""
        response = self.client.get(f'/location/{self.location.pk}/garden-shed/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Garden Shed Location Dashboard')
        self.assertContains(response, 'Temperature')
        self.assertContains(response, 'Humidity')

    def test_device_detail_with_statistics(self):
        """Test that device detail shows statistics."""
        response = self.client.get(f'/location/{self.location.pk}/garden-shed/')
        self.assertEqual(response.status_code, 200)

        # Check that context contains expected data
        self.assertIn('latest_reading', response.context)
        self.assertIn('hourly_avg', response.context)
        self.assertIn('daily_avg', response.context)
        self.assertIn('total_stats', response.context)

    def test_device_detail_nonexistent_location(self):
        """Test 404 for non-existent location."""
        response = self.client.get('/location/999999/nonexistent/')
        self.assertEqual(response.status_code, 404)

    def test_device_detail_url_patterns(self):
        """Test location detail URLs use stable IDs with matching slugs."""
        test_cases = [
            ('wine-cellar', 'Wine Cellar'),
            ('garage-bench', 'Garage Bench'),
            ('attic-north', 'Attic North'),
            ('back-porch', 'Back Porch')
        ]

        for location_slug, location_name in test_cases:
            # Create some data for this location
            location = ensure_location(location_name)
            device = create_device(f'{location_name} Sensor', location_name)
            Temperature.objects.create(
                device=device,
                temperature=20.0,
                humidity=50.0,
                timestamp=timezone.now()
            )

            response = self.client.get(f'/location/{location.pk}/{location_slug}/')
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, location_name)

    def test_device_detail_rejects_slug_collision_target(self):
        """Test that stable IDs prevent slug-equivalent locations from colliding."""
        room_a = ensure_location('Room A')
        room_a_device = create_device('Room A Sensor', 'Room A')
        Temperature.objects.create(
            device=room_a_device,
            temperature=20.0,
            humidity=50.0,
            timestamp=timezone.now()
        )

        room_dash_a = ensure_location('room-a')
        room_dash_a_device = create_device('room-a Sensor', 'room-a')
        Temperature.objects.create(
            device=room_dash_a_device,
            temperature=19.0,
            humidity=48.0,
            timestamp=timezone.now()
        )

        room_a_response = self.client.get(f'/location/{room_a.pk}/room-a/')
        self.assertEqual(room_a_response.status_code, 200)
        self.assertContains(room_a_response, 'Room A Location Dashboard')

        room_dash_a_response = self.client.get(f'/location/{room_dash_a.pk}/room-a/')
        self.assertEqual(room_dash_a_response.status_code, 200)
        self.assertContains(room_dash_a_response, 'room-a Location Dashboard')

        mismatched_slug_response = self.client.get(f'/location/{room_dash_a.pk}/room-a-2/')
        self.assertEqual(mismatched_slug_response.status_code, 404)


if __name__ == '__main__':
    import unittest
    unittest.main()
