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
        response = self.client.get('/location/garden-shed/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Garden Shed Location Dashboard')
        self.assertContains(response, 'Temperature')
        self.assertContains(response, 'Humidity')

    def test_device_detail_with_statistics(self):
        """Test that device detail shows statistics."""
        response = self.client.get('/location/garden-shed/')
        self.assertEqual(response.status_code, 200)

        # Check that context contains expected data
        self.assertIn('latest_reading', response.context)
        self.assertIn('hourly_avg', response.context)
        self.assertIn('daily_avg', response.context)
        self.assertIn('total_stats', response.context)

    def test_device_detail_nonexistent_location(self):
        """Test 404 for non-existent location."""
        response = self.client.get('/location/nonexistent/')
        self.assertEqual(response.status_code, 404)

    def test_device_detail_url_patterns(self):
        """Test slug resolution uses stored database locations."""
        test_cases = [
            ('wine-cellar', 'Wine Cellar'),
            ('garage-bench', 'Garage Bench'),
            ('attic-north', 'Attic North'),
            ('back-porch', 'Back Porch')
        ]

        for device_name, location in test_cases:
            # Create some data for this location
            device = create_device(f'{location} Sensor', location)
            Temperature.objects.create(
                device=device,
                temperature=20.0,
                humidity=50.0,
                timestamp=timezone.now()
            )

            response = self.client.get(f'/location/{device_name}/')
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, location)


if __name__ == '__main__':
    import unittest
    unittest.main()
