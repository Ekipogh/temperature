"""
Tests for the temperature daemon functionality.
"""

import os
import tempfile
from unittest.mock import MagicMock, patch

from django.test import TestCase

from homepage.models import Device, Location, Temperature
from homepage.test_utils import (
    MockSwitchBot,
    MockSwitchBotDevice,
    MockSwitchBotService,
)


class TemperatureDaemonTestCase(TestCase):
    """Base test case for daemon tests."""

    def setUp(self):
        """Set up test environment."""
        # Mock environment variables
        self.env_patcher = patch.dict(
            os.environ,
            {
                "SWITCHBOT_TOKEN": "test_token",
                "SWITCHBOT_SECRET": "test_secret",
                "TEMPERATURE_INTERVAL": "60",
            },
        )
        self.env_patcher.start()

        Device.objects.all().delete()
        self.locations = {
            name: Location.objects.create(name=name)
            for name in ["Living Room", "Bedroom", "Office", "Outdoor"]
        }
        self.switchbot_devices = [
            Device.objects.create(
                name="Living Room Sensor",
                location=self.locations["Living Room"],
                device_type="switchbot",
                mac_address="MAC001",
                is_active=True,
            ),
            Device.objects.create(
                name="Bedroom Sensor",
                location=self.locations["Bedroom"],
                device_type="switchbot",
                mac_address="MAC002",
                is_active=True,
            ),
            Device.objects.create(
                name="Office Sensor",
                location=self.locations["Office"],
                device_type="switchbot",
                mac_address="MAC003",
                is_active=True,
            ),
            Device.objects.create(
                name="Outdoor Sensor",
                location=self.locations["Outdoor"],
                device_type="switchbot",
                mac_address="MAC004",
                is_active=True,
            ),
        ]
        self.device_keys_by_location = {
            device.location.name: f"device_{device.pk}"
            for device in self.switchbot_devices
        }
        self.primary_device_key = self.device_keys_by_location["Living Room"]

        # Create a temporary log file for testing
        self.temp_log = tempfile.NamedTemporaryFile(delete=False, suffix=".log")
        self.temp_log_path = self.temp_log.name
        self.temp_log.close()

    def tearDown(self):
        """Clean up test environment."""
        self.env_patcher.stop()

        # Clean up temporary log file
        try:
            os.unlink(self.temp_log_path)
        except FileNotFoundError:
            pass


class TemperatureDaemonInitializationTests(TemperatureDaemonTestCase):
    """Test daemon initialization."""

    def test_daemon_initialization_success_production(self):
        """Test successful daemon initialization in production environment."""
        # Import here to avoid Django configuration issues
        with patch("scripts.temperature_daemon.django.setup"):
            with patch(
                "scripts.temperature_daemon.get_switchbot_service"
            ) as mock_service_factory:
                from scripts.temperature_daemon import TemperatureDaemon

                # Mock service
                mock_service = MockSwitchBotService()
                mock_service_factory.return_value = mock_service

                # Ensure production environment
                with patch.dict(os.environ, {"ENVIRONMENT": "production"}):
                    daemon = TemperatureDaemon()

                # Verify initialization
                self.assertTrue(daemon.running)
                self.assertEqual(daemon.interval, 60)
                self.assertEqual(len(daemon.devices), 4)
                self.assertEqual(daemon.service_cache, {})

    def test_daemon_initialization_success_preprod(self):
        """Test successful daemon initialization in preprod environment."""
        # Import here to avoid Django configuration issues
        with patch("scripts.temperature_daemon.django.setup"):
            with patch(
                "scripts.temperature_daemon.get_switchbot_service"
            ) as mock_service_factory:
                from scripts.temperature_daemon import TemperatureDaemon

                # Mock service
                mock_service = MockSwitchBotService()
                mock_service_factory.return_value = mock_service

                # Ensure preprod environment
                with patch.dict(os.environ, {"ENVIRONMENT": "preprod"}):
                    daemon = TemperatureDaemon()

                # Verify initialization
                self.assertTrue(daemon.running)
                self.assertEqual(daemon.interval, 60)
                self.assertEqual(len(daemon.devices), 4)
                self.assertEqual(daemon.service_cache, {})

    def test_daemon_initialization_missing_credentials_is_lazy(self):
        """Missing SwitchBot credentials should not crash daemon initialization."""
        # Import here to avoid Django configuration issues
        with patch("scripts.temperature_daemon.django.setup"):
            with patch(
                "scripts.temperature_daemon.get_switchbot_service"
            ) as mock_service_factory:
                from scripts.temperature_daemon import TemperatureDaemon

                # Mock service factory to raise ValueError for missing credentials
                mock_service_factory.side_effect = ValueError(
                    "SWITCHBOT_TOKEN and SWITCHBOT_SECRET must be set in environment variables"
                )

                # Remove credentials from environment
                with patch.dict(os.environ, {}, clear=True):
                    with patch.dict(os.environ, {"ENVIRONMENT": "production"}):
                        daemon = TemperatureDaemon()

                self.assertTrue(daemon.running)
                self.assertEqual(len(daemon.devices), 4)
                self.assertIsNone(daemon.get_device_status(self.primary_device_key))

    def test_daemon_initialization_uses_database_identifiers(self):
        """Database-configured devices should be used as the source of truth."""
        # Import here to avoid Django configuration issues
        with patch("scripts.temperature_daemon.django.setup"):
            with patch(
                "scripts.temperature_daemon.get_switchbot_service"
            ) as mock_service_factory:
                from scripts.temperature_daemon import TemperatureDaemon

                # Mock service
                mock_service = MockSwitchBotService()
                mock_service_factory.return_value = mock_service

                with patch.dict(os.environ, {}, clear=True):
                    with patch.dict(
                        os.environ,
                        {
                            "SWITCHBOT_TOKEN": "test_token",
                            "SWITCHBOT_SECRET": "test_secret",
                            "ENVIRONMENT": "production",
                        },
                    ):
                        daemon = TemperatureDaemon()

                self.assertEqual(
                    {
                        key: config["identifier"]
                        for key, config in daemon.devices.items()
                    },
                    {
                        f"device_{device.pk}": device.mac_address
                        for device in self.switchbot_devices
                    },
                )

    def test_daemon_initialization_ignores_legacy_env_device_list(self):
        """Legacy environment MAC variables should not define the daemon device list."""
        # Import here to avoid Django configuration issues
        with patch("scripts.temperature_daemon.django.setup"):
            with patch(
                "scripts.temperature_daemon.get_switchbot_service"
            ) as mock_service_factory:
                from scripts.temperature_daemon import TemperatureDaemon

                # Mock service
                mock_service = MockSwitchBotService()
                mock_service_factory.return_value = mock_service

                custom_env = {
                    "SWITCHBOT_TOKEN": "test_token",
                    "SWITCHBOT_SECRET": "test_secret",
                    "ENVIRONMENT": "production",
                    "LIVING_ROOM_MAC": "CUSTOM001",
                    "BEDROOM_MAC": "CUSTOM002",
                    "OFFICE_MAC": "CUSTOM003",
                    "OUTDOOR_MAC": "CUSTOM004",
                }

                with patch.dict(os.environ, custom_env):
                    daemon = TemperatureDaemon()

                self.assertEqual(
                    {
                        key: config["identifier"]
                        for key, config in daemon.devices.items()
                    },
                    {
                        f"device_{device.pk}": device.mac_address
                        for device in self.switchbot_devices
                    },
                )

    def test_device_configuration_structure(self):
        """Test that device configuration has the expected structure."""
        # Import here to avoid Django configuration issues
        with patch("scripts.temperature_daemon.django.setup"):
            with patch(
                "scripts.temperature_daemon.get_switchbot_service"
            ) as mock_service_factory:
                from scripts.temperature_daemon import TemperatureDaemon

                # Mock service
                mock_service = MockSwitchBotService()
                mock_service_factory.return_value = mock_service

                daemon = TemperatureDaemon()

                # Verify all expected devices are present
                expected_device_names = {
                    f"device_{device.pk}" for device in self.switchbot_devices
                }
                self.assertEqual(set(daemon.devices.keys()), expected_device_names)

                # Verify all identifiers are strings and include device metadata
                for device_name, config in daemon.devices.items():
                    self.assertIsInstance(config["identifier"], str)
                    self.assertTrue(
                        len(config["identifier"]) > 0,
                        f"Identifier for {device_name} should not be empty",
                    )
                    self.assertEqual(config["device_type"], "switchbot")
                    self.assertIn("location", config)


class TemperatureDaemonDataCollectionTests(TemperatureDaemonTestCase):
    """Test daemon data collection functionality."""

    def setUp(self):
        """Set up daemon for testing."""
        super().setUp()

        # Import and patch here to avoid import issues
        self.django_setup_patcher = patch("scripts.temperature_daemon.django.setup")
        self.django_setup_patcher.start()

        # Import after patching
        from homepage.test_utils import MockSwitchBotService

        # Create mock service with test data
        self.mock_service = MockSwitchBotService()
        self.mock_service.set_device_data("MAC001", 22.5, 65.0)  # Living Room
        self.mock_service.set_device_data("MAC002", 21.0, 58.0)  # Bedroom
        self.mock_service.set_device_data("MAC003", 23.5, 62.0)  # Office
        self.mock_service.set_device_data("MAC004", 15.5, 85.0)  # Outdoor

        # Patch the service factory to return our mock
        self.switchbot_service_patcher = patch(
            "scripts.temperature_daemon.get_switchbot_service"
        )

        mock_service_factory = self.switchbot_service_patcher.start()
        mock_service_factory.return_value = self.mock_service

        # Create daemon with test environment
        with patch.dict(os.environ, {"ENVIRONMENT": "test"}):
            from scripts.temperature_daemon import TemperatureDaemon

            self.daemon = TemperatureDaemon()

    def tearDown(self):
        """Clean up patches."""
        self.switchbot_service_patcher.stop()
        self.django_setup_patcher.stop()
        super().tearDown()

    def _uniform_cycle_readings(self, temperature: float, humidity: float) -> dict:
        """Create identical readings for all configured devices."""
        return {
            device_name: {
                "temperature": temperature,
                "humidity": humidity,
            }
            for device_name in self.daemon.devices.keys()
        }

    def _mixed_cycle_readings(self) -> dict:
        """Create a realistic fixed snapshot with different values per device."""
        return {
            self.device_keys_by_location["Living Room"]: {
                "temperature": 19.5,
                "humidity": 49.0,
            },
            self.device_keys_by_location["Bedroom"]: {
                "temperature": 20.1,
                "humidity": 47.0,
            },
            self.device_keys_by_location["Office"]: {
                "temperature": 23.2,
                "humidity": 44.0,
            },
            self.device_keys_by_location["Outdoor"]: {
                "temperature": 8.3,
                "humidity": 80.0,
            },
        }

    def test_get_temperature_success(self):
        """Test successful temperature reading."""
        temperature = self.daemon.get_temperature(self.primary_device_key)
        self.assertEqual(temperature, 22.5)

    def test_get_humidity_success(self):
        """Test successful humidity reading."""
        humidity = self.daemon.get_humidity(self.primary_device_key)
        self.assertEqual(humidity, 65.0)

    def test_get_device_status_success(self):
        """Test successful status retrieval for a configured device."""
        status = self.daemon.get_device_status(self.primary_device_key)
        self.assertEqual(status, {"temperature": 22.5, "humidity": 65.0})

    def test_get_temperature_device_not_found(self):
        """Test temperature reading from non-existent device."""
        temperature = self.daemon.get_temperature("nonexistent_device")
        self.assertIsNone(temperature)

    def test_get_temperature_device_failure(self):
        """Test temperature reading when device fails."""
        # Make device fail
        self.mock_service.set_device_failure(
            "MAC001", True, "Device communication error"
        )

        temperature = self.daemon.get_temperature(self.primary_device_key)
        self.assertIsNone(temperature)

    def test_get_temperature_invalid_range(self):
        """Test temperature reading with out-of-range values."""
        # Set invalid temperature
        self.mock_service.set_device_data("MAC001", -60.0, 50.0)

        temperature = self.daemon.get_temperature(self.primary_device_key)
        self.assertIsNone(temperature)

    def test_get_humidity_invalid_range(self):
        """Test humidity reading with out-of-range values."""
        # Set invalid humidity
        self.mock_service.set_device_data("MAC001", 20.0, 150.0)

        humidity = self.daemon.get_humidity(self.primary_device_key)
        self.assertIsNone(humidity)

    def test_get_temperature_auth_error_recovery(self):
        """Test temperature reading with authentication error recovery."""
        # Make service return None to simulate auth error recovery
        self.mock_service.set_device_failure("MAC001", True, "Authentication error")

        # Should return None on auth error
        temperature = self.daemon.get_temperature(self.primary_device_key)
        self.assertIsNone(temperature)

    def test_get_temperature_rate_limit_handling(self):
        """Test temperature reading with rate limit error handling."""
        # Simulate rate limit by making service fail initially
        self.mock_service.set_device_failure("MAC001", True, "Rate limit exceeded")

        # Should return None when rate limited
        temperature = self.daemon.get_temperature(self.primary_device_key)
        self.assertIsNone(temperature)

        # After clearing the failure, should work again
        self.mock_service.set_device_failure("MAC001", False)
        temperature = self.daemon.get_temperature(self.primary_device_key)
        self.assertEqual(temperature, 22.5)

    def test_store_temperature_success(self):
        """Test successful temperature storage."""
        success = self.daemon.store_temperature(self.primary_device_key, 22.5, 65.0)

        self.assertTrue(success)

        # Verify record was created
        temp_record = Temperature.objects.filter(
            device__location__name="Living Room"
        ).first()
        self.assertIsNotNone(temp_record)
        if temp_record:
            self.assertEqual(temp_record.temperature, 22.5)
            self.assertEqual(temp_record.humidity, 65.0)

    def test_store_temperature_invalid_type(self):
        """Test temperature storage with invalid data types."""
        # This would raise an exception in real code, but we'll test the behavior
        try:
            success = self.daemon.store_temperature(
                self.primary_device_key, "invalid_string", 65.0  # type: ignore
            )
            self.assertFalse(success)
        except (TypeError, ValueError):
            # Exception is acceptable for invalid input
            pass

        self.assertEqual(Temperature.objects.count(), 0)

    def test_store_temperature_unknown_device(self):
        """Test temperature storage for unknown device."""
        success = self.daemon.store_temperature("unknown_device", 22.5, 65.0)

        self.assertFalse(success)
        self.assertEqual(Temperature.objects.count(), 0)

    def test_flatline_detection_activates_after_five_identical_cycles(self):
        """Flatline detection should trigger for repeated per-device snapshots."""
        cycle_readings = self._mixed_cycle_readings()

        detections = []
        for _ in range(5):
            detections.append(self.daemon._update_flatline_state(cycle_readings))

        self.assertEqual(detections[:4], [False, False, False, False])
        self.assertTrue(detections[4])
        self.assertTrue(self.daemon.status["switchbot_flatline_detected"])
        self.assertIsNotNone(self.daemon.status["switchbot_flatline_since"])
        self.assertIn("flatline detected", self.daemon.status["current_error"].lower())

    def test_flatline_detection_skips_database_storage(self):
        """When flatline is active, daemon should skip writing to the database."""
        cycle_readings = self._mixed_cycle_readings()

        for _ in range(5):
            self.daemon._update_flatline_state(cycle_readings)

        cycle_success = self.daemon._store_cycle_readings(cycle_readings)

        self.assertTrue(cycle_success)
        self.assertTrue(self.daemon.status["switchbot_flatline_detected"])
        self.assertEqual(Temperature.objects.count(), 0)

    def test_flatline_detection_resumes_storage_when_values_change(self):
        """Daemon should resume DB writes and clear error after readings change."""
        flat_cycle = self._mixed_cycle_readings()

        for _ in range(5):
            self.daemon._update_flatline_state(flat_cycle)

        self.daemon._store_cycle_readings(flat_cycle)
        self.assertEqual(Temperature.objects.count(), 0)

        changed_cycle = {
            **flat_cycle,
            self.device_keys_by_location["Office"]: {
                "temperature": 23.4,
                "humidity": 44.0,
            },
        }
        cycle_success = self.daemon._store_cycle_readings(changed_cycle)

        self.assertTrue(cycle_success)
        self.assertFalse(self.daemon.status["switchbot_flatline_detected"])
        self.assertIsNone(self.daemon.status["current_error"])
        self.assertEqual(Temperature.objects.count(), len(self.daemon.devices))


class TemperatureDaemonMainLoopTests(TemperatureDaemonTestCase):
    """Test daemon main loop functionality."""

    def test_daemon_switchbot_service_is_loaded_lazily(self):
        """SwitchBot service should only be created when a SwitchBot device is read."""
        with patch("scripts.temperature_daemon.django.setup"):
            from scripts.temperature_daemon import TemperatureDaemon

            with patch.dict(os.environ, {"ENVIRONMENT": "production"}):
                with patch(
                    "scripts.temperature_daemon.get_switchbot_service"
                ) as mock_factory:
                    daemon = TemperatureDaemon()
                    mock_factory.assert_not_called()
                    mock_factory.return_value = MockSwitchBotService()
                    daemon.get_device_status(self.primary_device_key)
                    mock_factory.assert_called_once()

    def test_preprod_service_returns_random_values(self):
        """Test that PreProdSwitchBotService returns random values."""
        with patch("scripts.temperature_daemon.django.setup"):
            from services.switchbot_service import PreProdSwitchBotService

            service = PreProdSwitchBotService()

            # Test multiple calls to ensure randomness
            temps = [service.get_temperature("test_mac") for _ in range(5)]
            humidities = [service.get_humidity("test_mac") for _ in range(5)]

            # All values should be non-None
            self.assertTrue(all(t is not None for t in temps))
            self.assertTrue(all(h is not None for h in humidities))

            # Values should be in expected ranges
            for temp in temps:
                if temp is not None:
                    self.assertGreaterEqual(temp, 18.0)
                    self.assertLessEqual(temp, 25.0)

            for humidity in humidities:
                if humidity is not None:
                    self.assertGreaterEqual(humidity, 30.0)
                    self.assertLessEqual(humidity, 50.0)

            # Test device status method
            status = service.get_device_status("test_mac")
            self.assertIsNotNone(status)
            if status is not None:
                self.assertIn("temperature", status)
                self.assertIn("humidity", status)
                self.assertIn("battery", status)

    def test_daemon_ignores_host_collected_ble_devices(self):
        """Ruuvi and Govee devices should be skipped by the Docker daemon."""
        Device.objects.filter(device_type="switchbot").delete()
        Device.objects.create(
            name="Garage Ruuvi",
            location=Location.objects.create(name="Garage"),
            device_type="ruuvi",
            mac_address="AA:BB:CC:DD:EE:FF",
            is_active=True,
        )
        Device.objects.create(
            name="Landing Govee",
            location=Location.objects.create(name="Landing"),
            device_type="govee",
            mac_address="11:22:33:44:55:66",
            is_active=True,
        )

        with patch("scripts.temperature_daemon.django.setup"):
            with patch(
                "scripts.temperature_daemon.get_switchbot_service"
            ) as switchbot_factory:
                from scripts.temperature_daemon import TemperatureDaemon

                with patch.dict(
                    os.environ,
                    {"ENVIRONMENT": "production"},
                    clear=True,
                ):
                    daemon = TemperatureDaemon()

                self.assertEqual(len(daemon.devices), 0)
                switchbot_factory.assert_not_called()
