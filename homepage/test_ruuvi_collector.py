import os
from unittest.mock import patch

from django.test import TestCase

from homepage.models import Device, Location, Temperature
from homepage.test_utils import MockRuuviService


class RuuviCollectorTests(TestCase):
    """Tests for the host-side Ruuvi collector."""

    def test_collect_once_stores_ruuvi_readings(self):
        garage = Location.objects.create(name="Garage")
        Device.objects.create(
            name="Garage Ruuvi",
            location=garage,
            device_type="ruuvi",
            mac_address="AA:BB:CC:DD:EE:FF",
            is_active=True,
        )

        with patch("scripts.ruuvi_collector.get_ruuvi_service") as mock_factory:
            from scripts.ruuvi_collector import RuuviCollector

            mock_service = MockRuuviService()
            mock_service.set_device_data("AA:BB:CC:DD:EE:FF", 18.4, 52.1)
            mock_factory.return_value = mock_service

            with patch.dict(
                os.environ,
                {"ENVIRONMENT": "production", "RUUVI_POLL_INTERVAL": "60"},
            ):
                collector = RuuviCollector()

            self.assertTrue(collector.collect_once())

        reading = Temperature.objects.get(device__location__name="Garage")
        self.assertEqual(reading.temperature, 18.4)
        self.assertEqual(reading.humidity, 52.1)

    def test_collect_once_returns_false_without_ruuvi_devices(self):
        with patch("scripts.ruuvi_collector.get_ruuvi_service") as mock_factory:
            from scripts.ruuvi_collector import RuuviCollector

            mock_factory.return_value = MockRuuviService()
            collector = RuuviCollector()

        self.assertFalse(collector.collect_once())
        self.assertEqual(collector.status["device_count"], 0)
        self.assertEqual(Temperature.objects.count(), 0)
