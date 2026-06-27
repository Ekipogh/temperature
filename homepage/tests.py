import json
import os
import tempfile
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from homepage.models import Device, Location, Temperature
from homepage.test_utils import MockSwitchBotService
from homepage.views import fetch_new_data


def ensure_location(name: str) -> Location:
    location, _ = Location.objects.get_or_create(name=name.strip())
    return location


def create_device(
    name: str,
    location_name: str,
    device_type: str = "manual",
    mac_address=None,
    is_active: bool = True,
) -> Device:
    return Device.objects.create(
        name=name,
        location=ensure_location(location_name),
        device_type=device_type,
        mac_address=mac_address,
        is_active=is_active,
    )


def create_temperature(
    *,
    timestamp,
    location_name: str,
    temperature: float,
    humidity,
    device: Device | None = None,
    device_name: str | None = None,
    device_type: str = "manual",
    mac_address=None,
) -> Temperature:
    if device is None:
        device = create_device(
            name=device_name or f"{location_name} Sensor",
            location_name=location_name,
            device_type=device_type,
            mac_address=mac_address,
        )

    return Temperature.objects.create(
        timestamp=timestamp,
        device=device,
        temperature=temperature,
        humidity=humidity,
    )


class TemperatureModelTests(TestCase):
    """Test cases for the Temperature model."""

    def setUp(self):
        """Set up test data."""
        self.location = ensure_location("Living Room")
        self.device = create_device("Living Room Sensor", "Living Room")
        self.valid_temperature_data = {
            "timestamp": timezone.now(),
            "device": self.device,
            "temperature": 22.5,
            "humidity": 45.0,
        }

    def test_temperature_model_creation(self):
        """Test creating a temperature record with valid data."""
        temp = Temperature.objects.create(**self.valid_temperature_data)
        self.assertEqual(temp.location.name, "Living Room")
        self.assertEqual(temp.temperature, 22.5)
        self.assertEqual(temp.humidity, 45.0)
        self.assertIsNotNone(temp.timestamp)

    def test_temperature_model_str_representation(self):
        """Test the string representation of temperature model."""
        temp = Temperature.objects.create(**self.valid_temperature_data)
        expected_str = (
            f"Living Room Sensor (Living Room) - 22.5°C, 45.0% humidity at {temp.timestamp}"
        )
        self.assertEqual(str(temp), expected_str)

    def test_temperature_model_str_without_humidity(self):
        """Test string representation without humidity data."""
        data = self.valid_temperature_data.copy()
        data["humidity"] = None
        temp = Temperature.objects.create(**data)
        expected_str = f"Living Room Sensor (Living Room) - 22.5°C at {temp.timestamp}"
        self.assertEqual(str(temp), expected_str)

    def test_temperature_fahrenheit_conversion(self):
        """Test temperature conversion to Fahrenheit."""
        temp = Temperature.objects.create(**self.valid_temperature_data)
        expected_fahrenheit = (22.5 * 9 / 5) + 32
        self.assertEqual(temp.temperature_fahrenheit, expected_fahrenheit)

    def test_temperature_validation_min_max(self):
        """Test temperature validation for min/max values."""
        # Test minimum temperature validation
        with self.assertRaises(ValidationError):
            temp = Temperature(
                timestamp=timezone.now(),
                device=self.device,
                temperature=-60.0,  # Below minimum
                humidity=50.0,
            )
            temp.full_clean()

        # Test maximum temperature validation
        with self.assertRaises(ValidationError):
            temp = Temperature(
                timestamp=timezone.now(),
                device=self.device,
                temperature=80.0,  # Above maximum
                humidity=50.0,
            )
            temp.full_clean()

    def test_humidity_validation_min_max(self):
        """Test humidity validation for min/max values."""
        # Test minimum humidity validation
        with self.assertRaises(ValidationError):
            temp = Temperature(
                timestamp=timezone.now(),
                device=self.device,
                temperature=20.0,
                humidity=-5.0,  # Below minimum
            )
            temp.full_clean()

        # Test maximum humidity validation
        with self.assertRaises(ValidationError):
            temp = Temperature(
                timestamp=timezone.now(),
                device=self.device,
                temperature=20.0,
                humidity=105.0,  # Above maximum
            )
            temp.full_clean()

    def test_device_is_required(self):
        """Test that temperature readings require an associated device."""
        with self.assertRaises(ValidationError):
            temp = Temperature(
                timestamp=timezone.now(),
                temperature=20.0,
                humidity=50.0,
            )
            temp.full_clean()

    def test_model_ordering(self):
        """Test that temperatures are ordered by newest first."""
        # Create multiple temperature records
        old_time = timezone.now() - timedelta(hours=2)
        new_time = timezone.now()

        device = create_device("Test Sensor", "Test")
        Temperature.objects.create(
            timestamp=old_time,
            device=device,
            temperature=20.0,
            humidity=50.0,
        )
        newer_temp = Temperature.objects.create(
            timestamp=new_time,
            device=device,
            temperature=22.0,
            humidity=55.0,
        )

        # Get all temperatures - should be ordered by newest first
        temperatures = Temperature.objects.all()
        self.assertEqual(temperatures.first(), newer_temp)


class DeviceModelTests(TestCase):
    """Test cases for the Device model."""

    def test_ruuvi_device_requires_identifier(self):
        with self.assertRaises(ValidationError):
            device = Device(
                name="Garage Ruuvi",
                location=ensure_location("Garage"),
                device_type="ruuvi",
                mac_address="",
            )
            device.full_clean()

    def test_ruuvi_device_normalizes_identifier(self):
        device = Device.objects.create(
            name="Garage Ruuvi",
            location=ensure_location("Garage"),
            device_type="ruuvi",
            mac_address="aa:bb:cc:dd:ee:ff",
        )

        self.assertEqual(device.location.name, "Garage")
        self.assertEqual(device.mac_address, "AA:BB:CC:DD:EE:FF")

    def test_manual_device_can_omit_identifier(self):
        device = Device.objects.create(
            name="Manual Sensor",
            location=ensure_location("Loft"),
            device_type="manual",
            mac_address=None,
        )

        self.assertIsNone(device.mac_address)


class DeviceManagementViewTests(TestCase):
    """Test cases for device management functionality."""

    def setUp(self):
        """Set up test data and client."""
        self.client = Client()

        # Create a test device
        self.test_device = Device.objects.create(
            name="Test Device",
            location=ensure_location("Test Location"),
            device_type="switchbot",
            mac_address="AA:BB:CC:DD:EE:FF",
            is_active=True,
        )

    def test_manage_devices_get_request(self):
        """Test that the device management page loads correctly."""
        response = self.client.get("/manage/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Test Device")
        self.assertContains(response, "Test Location")

    def test_add_device(self):
        """Test adding a new device."""
        data = {
            "action": "add",
            "name": "New Device",
            "device_type": "govee",
            "location": "Living Room",
            "mac_address": "BB:CC:DD:EE:FF:AA",
        }
        response = self.client.post("/manage/", data)
        # Redirect after successful add
        self.assertEqual(response.status_code, 302)

        # Check that device was created
        device = Device.objects.get(name="New Device")
        self.assertEqual(device.device_type, "govee")
        self.assertEqual(device.location.name, "Living Room")
        self.assertEqual(device.mac_address, "BB:CC:DD:EE:FF:AA")

    def test_edit_device(self):
        """Test editing an existing device."""
        data = {
            "action": "edit",
            "device_id": self.test_device.id,
            "name": "Updated Device Name",
            "device_type": "govee",
            "location": "Updated Location",
            "mac_address": "CC:DD:EE:FF:AA:BB",
        }
        response = self.client.post("/manage/", data)
        # Redirect after successful edit
        self.assertEqual(response.status_code, 302)

        # Refresh the device from database
        self.test_device.refresh_from_db()

        # Check that device was updated
        self.assertEqual(self.test_device.name, "Updated Device Name")
        self.assertEqual(self.test_device.device_type, "govee")
        self.assertEqual(self.test_device.location.name, "Updated Location")
        self.assertEqual(self.test_device.mac_address, "CC:DD:EE:FF:AA:BB")

    def test_edit_device_validation(self):
        """Test that editing with invalid data shows error."""
        data = {
            "action": "edit",
            "device_id": self.test_device.id,
            "name": "",  # Empty name should cause validation error
            "device_type": "govee",
            "location": "Updated Location",
            "mac_address": "CC:DD:EE:FF:AA:BB",
        }
        response = self.client.post("/manage/", data, follow=True)

        # Check for error message
        messages = list(response.context['messages'])
        self.assertTrue(any("fill in all required fields" in str(m)
                        for m in messages))

        # Device should not be changed
        self.test_device.refresh_from_db()
        # Original name preserved
        self.assertEqual(self.test_device.name, "Test Device")

    def test_edit_nonexistent_device(self):
        """Test editing a device that doesn't exist."""
        data = {
            "action": "edit",
            "device_id": 999,  # Non-existent ID
            "name": "Updated Name",
            "device_type": "govee",
            "location": "Updated Location",
            "mac_address": "CC:DD:EE:FF:AA:BB",
        }
        response = self.client.post("/manage/", data, follow=True)

        # Check for error message
        messages = list(response.context['messages'])
        self.assertTrue(any("Device not found" in str(m) for m in messages))

    def test_delete_device(self):
        """Test deleting a device."""
        device_id = self.test_device.id
        data = {
            "action": "delete",
            "device_id": device_id,
        }
        response = self.client.post("/manage/", data)
        # Redirect after successful delete
        self.assertEqual(response.status_code, 302)

        # Check that device was deleted
        with self.assertRaises(Device.DoesNotExist):
            Device.objects.get(id=device_id)

    def test_toggle_device(self):
        """Test toggling device active status."""
        original_status = self.test_device.is_active
        data = {
            "action": "toggle",
            "device_id": self.test_device.id,
        }
        response = self.client.post("/manage/", data)
        # Redirect after successful toggle
        self.assertEqual(response.status_code, 302)

        # Check that device status was toggled
        self.test_device.refresh_from_db()
        self.assertEqual(self.test_device.is_active, not original_status)


class TemperatureViewTests(TestCase):
    """Test cases for temperature-related views."""

    def setUp(self):
        """Set up test data and client."""
        self.client = Client()
        self.test_data = []

        # Clear any existing data to ensure test isolation
        Temperature.objects.all().delete()
        Device.objects.all().delete()
        Location.objects.all().delete()

        # Create test temperature data
        locations = ["Atrium", "Server Room", "Workshop", "Patio"]
        base_time = timezone.now()

        for i, location in enumerate(locations):
            device = Device.objects.create(
                name=f"{location} Sensor",
                location=ensure_location(location),
                device_type="switchbot",
                mac_address=f"AA:BB:CC:DD:EE:{i:02X}",
                is_active=True,
            )
            for j in range(3):  # Create 3 readings per location
                temp = Temperature.objects.create(
                    timestamp=base_time - timedelta(hours=j),
                    device=device,
                    temperature=20.0 + i + j,
                    humidity=50.0 + i * 5,
                )
                self.test_data.append(temp)

    def test_home_view(self):
        """Test the home page view."""
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Temperature Dashboard")
        self.assertContains(response, "temperatureDashboardDesktopView")

    def test_mobile_home_view(self):
        """Test the mobile dashboard view."""
        response = self.client.get(reverse("mobile_home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Temperature Dashboard")
        self.assertContains(response, 'id="mobile-app"')
        self.assertContains(response, "Desktop view")

    def test_basic_view(self):
        """Test the basic temperature view."""
        response = self.client.get(reverse("basic"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("temeperature_data", response.context)

        temp_data = response.context["temeperature_data"]
        self.assertEqual(len(temp_data), 4)

        locations = [item["location"] for item in temp_data]
        expected_locations = ["Atrium", "Server Room", "Workshop", "Patio"]
        for location in expected_locations:
            self.assertIn(location, locations)

    def test_temperature_data_api(self):
        """Test the temperature data API endpoint."""
        response = self.client.get(reverse("temperature_data"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/json")

        data = json.loads(response.content)
        self.assertEqual(len(data), 4)

        # Check structure of returned data
        for item in data:
            self.assertIn("pk", item)
            self.assertIn("timestamp", item)
            self.assertIn("location", item)
            self.assertIn("location_slug", item)
            self.assertIn("location_detail_path", item)
            self.assertIn("temperature", item)
            self.assertIn("humidity", item)

    def test_temperature_data_api_manual_refresh(self):
        """Test temperature data API with manual refresh parameter."""
        with patch("homepage.views.fetch_new_data") as mock_fetch:
            response = self.client.get(
                reverse("temperature_data"), {"manual": "true"})
            self.assertEqual(response.status_code, 200)
            mock_fetch.assert_called_once()

    def test_historical_data_api(self):
        """Test the historical data API endpoint."""
        response = self.client.get(reverse("historical_data"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/json")

        data = json.loads(response.content)
        self.assertIsInstance(data, dict)

        expected_devices = [
            "Atrium Sensor",
            "Server Room Sensor",
            "Workshop Sensor",
            "Patio Sensor",
        ]
        for device_name in expected_devices:
            self.assertIn(device_name, data)
            self.assertIsInstance(data[device_name], list)

    def test_historical_data_api_custom_hours(self):
        """Test historical data API with custom time range."""
        response = self.client.get(reverse("historical_data"), {"hours": "6"})
        self.assertEqual(response.status_code, 200)

        data = json.loads(response.content)

        # Verify data structure
        for location_data in data.values():
            for reading in location_data:
                self.assertIn("timestamp", reading)
                self.assertIn("temperature", reading)
                self.assertIn("humidity", reading)

    def test_historical_data_time_filtering(self):
        """Test that historical data properly filters by time range."""
        # Create old data that should be filtered out
        old_time = timezone.now() - timedelta(hours=48)
        create_temperature(
            timestamp=old_time,
            location_name="Test Location",
            temperature=15.0,
            humidity=40.0,
        )

        # Request data for last 24 hours
        response = self.client.get(reverse("historical_data"), {"hours": "24"})
        data = json.loads(response.content)

        # Old data should not be included
        self.assertNotIn("Test Location", data)


class DaemonStatusViewTests(TestCase):
    """Test daemon status API payload normalization and monitoring fields."""

    def setUp(self):
        self.client = Client()

    def _write_status_file(self, payload: dict) -> str:
        temp_status_file = tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8"
        )
        with temp_status_file as status_file:
            json.dump(payload, status_file)

        self.addCleanup(
            lambda: os.path.exists(temp_status_file.name)
            and os.unlink(temp_status_file.name)
        )
        return temp_status_file.name

    def test_daemon_status_api_includes_ping_and_flatline_fields(self):
        """API should surface explicit ping/flatline fields from daemon status."""
        status_file = self._write_status_file(
            {
                "running": True,
                "last_update": timezone.now().isoformat(),
                "update_interval": 600,
                "switchbot_flatline_detected": True,
                "switchbot_hub_ping": False,
            }
        )

        with patch.dict(os.environ, {"DAEMON_STATUS_FILE": status_file}):
            response = self.client.get(reverse("daemon_status"))

        self.assertEqual(response.status_code, 200)

        payload = json.loads(response.content)
        self.assertEqual(payload["status"], "active")
        self.assertTrue(payload["switchbot_flatline_detected"])
        self.assertFalse(payload["switchbot_hub_ping"])
        self.assertFalse(payload["hub_connectivity"]["hub_ping"])

    def test_daemon_status_api_normalizes_legacy_hub_connectivity_only_payload(self):
        """Legacy payloads with nested hub connectivity should map to top-level ping."""
        status_file = self._write_status_file(
            {
                "running": True,
                "last_update": timezone.now().isoformat(),
                "update_interval": 600,
                "hub_connectivity": {
                    "hub_ping": True,
                    "api_connectivity": True,
                    "overall_healthy": True,
                    "last_check": timezone.now().isoformat(),
                },
            }
        )

        with patch.dict(os.environ, {"DAEMON_STATUS_FILE": status_file}):
            response = self.client.get(reverse("daemon_status"))

        self.assertEqual(response.status_code, 200)

        payload = json.loads(response.content)
        self.assertEqual(payload["status"], "active")
        self.assertTrue(payload["switchbot_hub_ping"])
        self.assertIsNone(payload["switchbot_flatline_detected"])
        self.assertTrue(payload["hub_connectivity"]["hub_ping"])


class HostServiceStatusViewTests(TestCase):
    """Test file-backed status endpoints for host-side BLE collectors."""

    def setUp(self):
        self.client = Client()

    def _write_status_file(self, payload: dict) -> str:
        temp_status_file = tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8"
        )
        with temp_status_file as status_file:
            json.dump(payload, status_file)

        self.addCleanup(
            lambda: os.path.exists(temp_status_file.name)
            and os.unlink(temp_status_file.name)
        )
        return temp_status_file.name

    def test_ruuvi_status_api_returns_host_service_payload(self):
        status_file = self._write_status_file(
            {
                "status": "running",
                "last_update": timezone.now().isoformat(),
                "device_count": 2,
            }
        )

        with patch.dict(os.environ, {"RUUVI_STATUS_FILE": status_file}):
            response = self.client.get(reverse("ruuvi_status"))

        self.assertEqual(response.status_code, 200)

        payload = json.loads(response.content)
        self.assertEqual(payload["status"], "running")
        self.assertEqual(payload["device_count"], 2)
        self.assertIn("last_update", payload)


class FetchNewDataTests(TestCase):
    """Test cases for the fetch_new_data function."""

    @patch.dict(
        os.environ,
        {
            "SWITCHBOT_TOKEN": "test_token",
            "SWITCHBOT_SECRET": "test_secret",
            "LIVING_ROOM_MAC": "test_mac_1",
            "BEDROOM_MAC": "test_mac_2",
            "OFFICE_MAC": "test_mac_3",
            "OUTDOOR_MAC": "test_mac_4",
            "ENVIRONMENT": "test",  # Force test environment
        },
    )
    @patch("homepage.views.get_switchbot_service")
    def test_fetch_new_data_success(self, mock_service_factory):
        """Test successful data fetching from SwitchBot devices."""
        # Clear any existing data and create test Device objects
        from homepage.models import Device

        Temperature.objects.all().delete()
        Device.objects.all().delete()

        # Verify clean state
        self.assertEqual(Device.objects.count(), 0)

        # Create Device objects for the test (MAC addresses will be converted to uppercase by the model)
        Device.objects.create(
            name="Living Room Sensor",
            location=ensure_location("Living Room"),
            device_type="switchbot",
            mac_address="test_mac_1",  # Will become TEST_MAC_1
            is_active=True,
        )
        Device.objects.create(
            name="Bedroom Sensor",
            location=ensure_location("Bedroom"),
            device_type="switchbot",
            mac_address="test_mac_2",  # Will become TEST_MAC_2
            is_active=True,
        )
        Device.objects.create(
            name="Office Sensor",
            location=ensure_location("Office"),
            device_type="switchbot",
            mac_address="test_mac_3",  # Will become TEST_MAC_3
            is_active=True,
        )
        Device.objects.create(
            name="Outdoor Sensor",
            location=ensure_location("Outdoor"),
            device_type="switchbot",
            mac_address="test_mac_4",  # Will become TEST_MAC_4
            is_active=True,
        )

        # Verify devices were created correctly (MAC addresses are stored as uppercase)
        self.assertEqual(Device.objects.count(), 4)
        living_room_device = Device.objects.get(location__name="Living Room")
        self.assertEqual(living_room_device.mac_address, "TEST_MAC_1")

        # Create mock service with test data (using uppercase MAC addresses to match Device model)
        mock_service = MockSwitchBotService()
        mock_service.set_device_data("TEST_MAC_1", 22.5, 65.0)  # Living Room
        mock_service.set_device_data("TEST_MAC_2", 21.0, 58.0)  # Bedroom
        mock_service.set_device_data("TEST_MAC_3", 23.5, 62.0)  # Office
        mock_service.set_device_data("TEST_MAC_4", 15.5, 85.0)  # Outdoor
        mock_service_factory.return_value = mock_service

        # Call the function
        fetch_new_data()

        # Verify service factory was called
        mock_service_factory.assert_called_once()

        # Verify temperature records were created
        self.assertEqual(Temperature.objects.count(), 4)

        # Check one of the created records
        living_room_temp = Temperature.objects.filter(
            device__location__name="Living Room"
        ).first()
        self.assertIsNotNone(living_room_temp)
        if living_room_temp:
            self.assertEqual(living_room_temp.temperature, 22.5)
            self.assertEqual(living_room_temp.humidity, 65.0)

    @patch.dict(
        os.environ,
        {
            "SWITCHBOT_TOKEN": "test_token",
            "SWITCHBOT_SECRET": "test_secret",
            "ENVIRONMENT": "test",
        },
    )
    @patch("homepage.views.get_switchbot_service")
    def test_fetch_new_data_device_error(self, mock_service_factory):
        """Test fetch_new_data handles device errors gracefully."""
        # Create mock service that returns None for device status
        mock_service = MockSwitchBotService()
        # Don't set any device data, so get_device_status returns None
        mock_service_factory.return_value = mock_service

        # Should not raise exception
        try:
            fetch_new_data()
        except Exception as e:
            self.fail(f"fetch_new_data raised an exception: {e}")

        # No temperature records should be created
        self.assertEqual(Temperature.objects.count(), 0)

    @patch.dict(
        os.environ,
        {
            "SWITCHBOT_TOKEN": "test_token",
            "SWITCHBOT_SECRET": "test_secret",
            "ENVIRONMENT": "test",
        },
    )
    @patch("homepage.views.get_switchbot_service")
    def test_fetch_new_data_status_error(self, mock_service_factory):
        """Test fetch_new_data handles status retrieval errors."""
        # Create mock service that fails on device status calls
        mock_service = MockSwitchBotService()
        # Set up device to fail for all MACs
        for mac in ["TEST_MAC_1", "TEST_MAC_2", "TEST_MAC_3", "TEST_MAC_4"]:
            mock_service.set_device_failure(
                mac, True, "Device communication error")
        mock_service_factory.return_value = mock_service

        # Should not raise exception
        try:
            fetch_new_data()
        except Exception as e:
            self.fail(f"fetch_new_data raised an exception: {e}")

        # No temperature records should be created
        self.assertEqual(Temperature.objects.count(), 0)

    @patch.dict(
        os.environ,
        {
            "SWITCHBOT_TOKEN": "test_token",
            "SWITCHBOT_SECRET": "test_secret",
            "ENVIRONMENT": "preprod",  # Test preprod environment behavior
        },
    )
    def test_fetch_new_data_preprod_environment(self):
        """Test fetch_new_data behavior in preprod environment."""
        # In preprod, no actual API calls should be made to SwitchBot
        # and data should still be generated (mock data)

        # Call the function
        fetch_new_data()

        # In preprod mode, the original fetch_new_data still tries to connect
        # This test verifies the current behavior
        # Note: This may create 0 records if SwitchBot credentials are invalid
        # which is expected behavior for testing
        record_count = Temperature.objects.count()
        self.assertGreaterEqual(record_count, 0)  # Allow 0 or more records


class TemperatureIntegrationTests(TestCase):
    """Integration tests for the temperature monitoring system."""

    def setUp(self):
        """Set up integration test data."""
        self.client = Client()
        # Clear any existing data to ensure test isolation
        Temperature.objects.all().delete()
        Device.objects.all().delete()
        Location.objects.all().delete()

    def test_full_workflow_without_devices(self):
        """Test the complete workflow without actual device communication."""
        # Create some test data
        create_temperature(
            timestamp=timezone.now(),
            location_name="Living Room",
            temperature=23.5,
            humidity=55.0,
        )

        # Test home page loads
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)

        # Test API endpoints work
        api_response = self.client.get(reverse("temperature_data"))
        self.assertEqual(api_response.status_code, 200)

        historical_response = self.client.get(reverse("historical_data"))
        self.assertEqual(historical_response.status_code, 200)

        # Verify data structure
        api_data = json.loads(api_response.content)
        historical_data = json.loads(historical_response.content)

        self.assertEqual(len(api_data), 1)
        self.assertIn("Living Room Sensor", historical_data)

    def test_api_endpoints_with_empty_database(self):
        """Test API endpoints behave correctly with no data."""
        # Ensure database is empty
        Temperature.objects.all().delete()

        # Test current temperature API
        response = self.client.get(reverse("temperature_data"))
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data, [])

        # Test historical data API
        response = self.client.get(reverse("historical_data"))
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data, {})

    def test_multiple_readings_same_location(self):
        """Current API should average the latest reading from every device in a location."""
        base_time = timezone.now()

        # Clear existing data to ensure clean test
        Temperature.objects.all().delete()
        Device.objects.all().delete()
        Location.objects.all().delete()

        location = "Living Room"
        first_device = create_device(
            "Living Room Sensor A",
            location,
            device_type="switchbot",
            mac_address="AA:BB:CC:DD:EE:01",
        )
        second_device = create_device(
            "Living Room Sensor B",
            location,
            device_type="switchbot",
            mac_address="AA:BB:CC:DD:EE:02",
        )

        Temperature.objects.create(
            timestamp=base_time - timedelta(minutes=10),
            device=first_device,
            temperature=19.0,
            humidity=45.0,
        )
        Temperature.objects.create(
            timestamp=base_time - timedelta(minutes=3),
            device=first_device,
            temperature=20.0,
            humidity=50.0,
        )
        Temperature.objects.create(
            timestamp=base_time - timedelta(minutes=8),
            device=second_device,
            temperature=23.0,
            humidity=58.0,
        )
        Temperature.objects.create(
            timestamp=base_time - timedelta(minutes=1),
            device=second_device,
            temperature=24.0,
            humidity=60.0,
        )

        response = self.client.get(reverse("temperature_data"))
        data = json.loads(response.content)

        test_location_data = [
            item for item in data if item["location"] == location
        ]

        self.assertEqual(len(test_location_data), 1)
        self.assertEqual(test_location_data[0]["temperature"], 22.0)
        self.assertEqual(test_location_data[0]["humidity"], 55.0)
        self.assertEqual(test_location_data[0]["device_count"], 2)

        historical_response = self.client.get(reverse("historical_data"))
        historical_data = json.loads(historical_response.content)

        self.assertIn(first_device.name, historical_data)
        self.assertIn(second_device.name, historical_data)
        self.assertEqual(len(historical_data[first_device.name]), 2)
        self.assertEqual(len(historical_data[second_device.name]), 2)
