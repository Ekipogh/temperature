import json
import logging
import os
import random
import signal
import subprocess
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Union

# Load environment variables from .env file
from dotenv import load_dotenv

import django
from django.utils import timezone

load_dotenv(Path(__file__).parent.parent / ".env")

# Adjust the Python path to include the project directory
project_dir = Path(__file__).parent.parent  # Point to project root
sys.path.append(str(project_dir))

# Setup Django
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "temperature.settings")
django.setup()

# Import shared services
from services.switchbot_service import get_device_configs, get_switchbot_service

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.FileHandler("temperature_daemon.log"), logging.StreamHandler()],
)
logger = logging.getLogger(__name__)


class TemperatureDaemon:
    """A daemon to periodically read temperature data from SwitchBot devices."""

    HOST_COLLECTED_DEVICE_TYPES = {"govee", "ruuvi", "manual"}

    def __init__(self):
        self.running = True
        # Increased default interval to 10 minutes (600 seconds) to be API-friendly
        self.interval = int(os.getenv("TEMPERATURE_INTERVAL", "600"))  # seconds

        # Increased rate limit sleep to 5 minutes to avoid hitting API limits
        self.rate_limit_sleep_time = int(
            os.getenv("RATE_LIMIT_SLEEP_TIME", "300")
        )  # seconds

        # Initialize retry state BEFORE device initialization
        self.rate_limit_retry_count = 0
        self.max_retry_interval = 24 * 60 * 60  # 24 hours in seconds
        self.base_retry_interval = 60  # Start with 1 minute
        self.last_rate_limit_time = None

        # Initialize status tracking BEFORE device initialization
        self.iteration_counter = 0
        self.status_file = Path(
            os.getenv(
                "DAEMON_STATUS_FILE",
                Path(__file__).parent.parent / "daemon_status.json",
            )
        )
        self.last_successful_reading = None
        self.start_time = datetime.now()

        try:
            configured_flatline_window = int(
                os.getenv("SWITCHBOT_FLATLINE_WINDOW_SIZE", "5")
            )
        except ValueError:
            configured_flatline_window = 5
            logger.warning(
                "Invalid SWITCHBOT_FLATLINE_WINDOW_SIZE value, falling back to 5"
            )

        self.flatline_window_size = max(2, configured_flatline_window)
        self._recent_cycle_signatures = deque(maxlen=self.flatline_window_size)
        self._flatline_active = False
        self._flatline_signature = None
        self._flatline_started_at = None
        self._flatline_error_prefix = "SwitchBot API flatline detected"

        self.status = {
            "status": "starting",
            "last_check": None,
            "last_successful_reading": None,
            "total_readings": 0,
            "error_count": 0,
            "current_error": None,
            "uptime_seconds": 0,
            "next_check_in": self.interval,
            "daemon_pid": os.getpid(),
            "iteration_counter": 0,
            "temperature_device_status": "unknown",
            "humidity_device_status": "unknown",
            "api_rate_limited": False,
            "rate_limit_retry_count": 0,
            "last_rate_limit_time": None,
            "retry_interval": None,
            "update_interval": self.interval,
            "switchbot_flatline_detected": False,
            "switchbot_flatline_since": None,
            "switchbot_flatline_window_size": self.flatline_window_size,
            "switchbot_flatline_signature": None,
            "switchbot_hub_ping": None,
            "switchbot_api_connectivity": None,
            "switchbot_overall_connectivity": None,
            "switchbot_connectivity_last_check": None,
            "hub_connectivity": {
                "hub_ping": None,
                "api_connectivity": None,
                "overall_healthy": None,
                "last_check": None,
            },
        }

        # Setup signal handlers for graceful shutdown
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

        self.service_cache = {}

        # Initialize devices (now all required attributes are available)
        self._init_devices()

        logger.info(f"TemperatureDaemon initialized with {len(self.devices)} devices")

    def _check_hub_connectivity(self, hub_ip: Optional[str] = None) -> bool:
        """Check if SwitchBot hub is reachable on local network via ping."""
        # Default hub IP - you should configure this for your network
        if not hub_ip:
            hub_ip = os.getenv("SWITCHBOT_HUB_IP", "192.168.1.100")  # Configure this

        try:
            # Use ping command appropriate for the OS
            if os.name == "nt":  # Windows
                result = subprocess.run(
                    ["ping", "-n", "1", "-w", "3000", hub_ip],  # 3 second timeout
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
            else:  # Linux/Mac
                result = subprocess.run(
                    ["ping", "-c", "1", "-W", "3", hub_ip],  # 3 second timeout
                    capture_output=True,
                    text=True,
                    timeout=5,
                )

            is_reachable = result.returncode == 0

            if is_reachable:
                logger.debug(f"SwitchBot hub at {hub_ip} is reachable")
            else:
                logger.warning(f"SwitchBot hub at {hub_ip} is not reachable")

            return is_reachable

        except subprocess.TimeoutExpired:
            logger.warning(f"Ping to SwitchBot hub {hub_ip} timed out")
            return False
        except Exception as e:
            logger.error(f"Error pinging SwitchBot hub {hub_ip}: {e}")
            return False

    def _check_hub_api_connectivity(self) -> bool:
        """Check SwitchBot API connectivity by making a simple API call."""
        try:
            switchbot_devices = self._get_devices_by_type("switchbot")
            if not switchbot_devices:
                logger.info(
                    "No SwitchBot devices configured, skipping API connectivity check"
                )
                return False

            switchbot_service = self._get_service("switchbot")
            if switchbot_service is None:
                return False

            test_device = next(iter(switchbot_devices.values()))
            mac_address = test_device.get("identifier")
            if not mac_address:
                logger.warning(
                    "SwitchBot device missing identifier for API connectivity check"
                )
                return False

            # Make a quick status call to test API connectivity
            device = switchbot_service.connect(mac_address)
            status = device.status()

            if status is not None:
                logger.debug(f"SwitchBot API is responsive (tested with {test_device})")
                return True
            else:
                logger.warning("SwitchBot API returned no status")
                return False

        except Exception as e:
            error_str = str(e).lower()

            if "429" in str(e) or "rate limit" in error_str:
                logger.warning("SwitchBot API rate limited (API is working)")
                return True  # Rate limit means API is working, just restricted
            elif "401" in str(e) or "authentication" in error_str:
                logger.warning("SwitchBot API authentication issue")
                return True  # Auth issue means API is reachable
            elif "timeout" in error_str or "connection" in error_str:
                logger.error(f"SwitchBot API connectivity issue: {e}")
                return False
            else:
                logger.error(f"Unknown SwitchBot API error: {e}")
                return False

    def _perform_connectivity_checks(self) -> Dict[str, Union[bool, None]]:
        """Perform comprehensive connectivity checks for SwitchBot hub and API."""
        results: Dict[str, Union[bool, None]] = {
            "hub_ping": False,
            "api_connectivity": False,
            "overall_healthy": False,
        }

        try:
            # Check hub network connectivity
            hub_ip = os.getenv("SWITCHBOT_HUB_IP")
            if hub_ip:
                results["hub_ping"] = self._check_hub_connectivity(hub_ip)
            else:
                logger.info("SWITCHBOT_HUB_IP not configured, skipping ping check")
                results["hub_ping"] = None  # Unknown state

            # Check API connectivity
            results["api_connectivity"] = self._check_hub_api_connectivity()

            # Overall health assessment
            if results["hub_ping"] is None:
                # If ping check is not configured, base health on API only
                results["overall_healthy"] = results["api_connectivity"]
            else:
                # Both ping and API should be working for full health
                results["overall_healthy"] = (
                    results["hub_ping"] and results["api_connectivity"]
                )

            # Log connectivity status
            if results["overall_healthy"]:
                logger.debug("SwitchBot connectivity: All systems healthy")
            else:
                status_msg = []
                if results["hub_ping"] is False:
                    status_msg.append("Hub unreachable")
                if not results["api_connectivity"]:
                    status_msg.append("API unresponsive")
                logger.warning(
                    f"SwitchBot connectivity issues: {', '.join(status_msg)}"
                )

            return results

        except Exception as e:
            logger.error(f"Error during connectivity checks: {e}")
            return results

    def _build_fallback_device_configs(self) -> Dict[str, Dict[str, str]]:
        """Build backward-compatible SwitchBot device configs from environment variables."""
        location_map = {
            "living_room_thermometer": "Living Room",
            "bedroom_thermometer": "Bedroom",
            "office_thermometer": "Office",
            "outdoor_thermometer": "Outdoor",
        }

        return {
            device_key: {
                "identifier": mac_address,
                "location": location_map.get(device_key, "Unknown"),
                "device_type": "switchbot",
                "name": device_key,
            }
            for device_key, mac_address in get_device_configs().items()
            if mac_address
        }

    def _load_database_devices(self) -> Dict[str, Dict[str, str]]:
        """Load active SwitchBot devices from the Device model."""
        from homepage.models import Device

        active_devices = list(
            Device.objects.filter(is_active=True).order_by("location", "name")
        )

        if not active_devices:
            return {}

        host_collected_devices = [
            f"{device.name} ({device.device_type})"
            for device in active_devices
            if device.device_type in self.HOST_COLLECTED_DEVICE_TYPES
        ]
        if host_collected_devices:
            logger.info(
                "Skipping host-collected devices in temperature daemon: %s",
                host_collected_devices,
            )

        devices = {}
        for device in active_devices:
            if device.device_type != "switchbot":
                continue

            if not device.mac_address:
                logger.warning(
                    "Skipping device %s because no identifier is configured",
                    device.name,
                )
                continue

            device_key = f"device_{device.pk}"
            devices[device_key] = {
                "identifier": device.mac_address or "",
                "location": device.location,
                "device_type": device.device_type,
                "name": device.name,
            }

        return devices

    def _init_devices(self):
        """Initialize device configuration from the database or legacy env vars."""
        database_devices = self._load_database_devices()
        if database_devices:
            self.devices = database_devices
        else:
            from homepage.models import Device

            if Device.objects.filter(is_active=True).exists():
                self.devices = {}
            else:
                self.devices = self._build_fallback_device_configs()

        if not self._has_devices_of_type("switchbot") and self._flatline_active:
            self._recent_cycle_signatures.clear()
            self._clear_flatline_mode()

        logger.info(
            "Configured %s devices: %s",
            len(self.devices),
            [
                f"{config['name']} ({config['device_type']})"
                for config in self.devices.values()
            ],
        )

    def _get_devices_by_type(self, device_type: str) -> Dict[str, Dict[str, str]]:
        return {
            device_key: config
            for device_key, config in self.devices.items()
            if config.get("device_type") == device_type
        }

    def _has_devices_of_type(self, device_type: str) -> bool:
        return any(
            config.get("device_type") == device_type for config in self.devices.values()
        )

    def _get_service(self, device_type: str):
        if device_type in self.service_cache:
            return self.service_cache[device_type]

        try:
            if device_type == "switchbot":
                service = get_switchbot_service()
            else:
                service = None
        except Exception as exc:
            logger.error("Failed to initialize %s service: %s", device_type, exc)
            service = None

        self.service_cache[device_type] = service
        return service

    def _build_cycle_signature(
        self, cycle_readings: Dict[str, Dict[str, Optional[float]]]
    ):
        """Build a normalized cycle snapshot used for flatline detection."""
        if not cycle_readings:
            return None

        signature = []
        for device_name in sorted(cycle_readings.keys()):
            reading = cycle_readings.get(device_name)
            if not reading:
                return None

            temperature = reading.get("temperature")
            humidity = reading.get("humidity")
            if temperature is None or humidity is None:
                return None

            try:
                normalized_temperature = round(float(temperature), 2)
                normalized_humidity = round(float(humidity), 2)
            except (TypeError, ValueError):
                return None

            signature.append((normalized_temperature, normalized_humidity))

        return tuple(signature)

    def _activate_flatline_mode(self, device_names, signature) -> None:
        """Enable flatline guard and surface API issue in daemon status."""
        if self._flatline_active and self._flatline_signature == signature:
            return

        self._flatline_active = True
        self._flatline_signature = signature
        self._flatline_started_at = datetime.now()

        signature_map = {}
        for device_name, pair in zip(sorted(device_names), signature):
            signature_map[device_name] = {
                "temperature": pair[0],
                "humidity": pair[1],
            }

        self.status["switchbot_flatline_detected"] = True
        self.status["switchbot_flatline_since"] = self._flatline_started_at.isoformat()
        self.status["switchbot_flatline_signature"] = signature_map
        self.status["error_count"] = self.status.get("error_count", 0) + 1
        self.status["current_error"] = (
            f"{self._flatline_error_prefix}: latest {self.flatline_window_size} cycles "
            "returned an identical per-device temperature/humidity snapshot. "
            "Database writes paused until readings change."
        )
        logger.error(self.status["current_error"])

    def _clear_flatline_mode(self) -> None:
        """Disable flatline guard once readings change again."""
        if not self._flatline_active:
            return

        self._flatline_active = False
        self._flatline_signature = None
        self._flatline_started_at = None

        self.status["switchbot_flatline_detected"] = False
        self.status["switchbot_flatline_since"] = None
        self.status["switchbot_flatline_signature"] = None

        current_error = self.status.get("current_error")
        if isinstance(current_error, str) and current_error.startswith(
            self._flatline_error_prefix
        ):
            self.status["current_error"] = None

        logger.info(
            "SwitchBot readings changed, flatline guard disabled and database writes resumed"
        )

    def _update_flatline_state(
        self, cycle_readings: Dict[str, Dict[str, Optional[float]]]
    ) -> bool:
        """Track rolling cycle signatures and toggle flatline guard state."""
        signature = self._build_cycle_signature(cycle_readings)

        if signature is None:
            self._recent_cycle_signatures.clear()
            return self._flatline_active

        self._recent_cycle_signatures.append(signature)

        has_full_window = (
            len(self._recent_cycle_signatures) == self.flatline_window_size
        )
        is_identical_window = has_full_window and all(
            past_signature == self._recent_cycle_signatures[0]
            for past_signature in self._recent_cycle_signatures
        )

        if is_identical_window:
            self._activate_flatline_mode(cycle_readings.keys(), signature)
            return True

        if self._flatline_active and signature != self._flatline_signature:
            self._clear_flatline_mode()

        return self._flatline_active

    def _store_cycle_readings(
        self, cycle_readings: Dict[str, Dict[str, Optional[float]]]
    ) -> bool:
        """Persist a cycle of readings, keeping SwitchBot flatline checks isolated."""
        switchbot_readings = {
            device_name: reading
            for device_name, reading in cycle_readings.items()
            if self.devices.get(device_name, {}).get("device_type") == "switchbot"
        }
        other_readings = {
            device_name: reading
            for device_name, reading in cycle_readings.items()
            if self.devices.get(device_name, {}).get("device_type") != "switchbot"
        }

        flatline_active = False
        if switchbot_readings:
            flatline_active = self._update_flatline_state(switchbot_readings)
        elif self._flatline_active:
            self._recent_cycle_signatures.clear()
            self._clear_flatline_mode()

        cycle_success = False

        if flatline_active:
            logger.warning(
                "SwitchBot flatline guard active, skipping SwitchBot database writes this cycle"
            )
            if switchbot_readings:
                cycle_success = True
        else:
            for device_name, reading in switchbot_readings.items():
                temperature = reading.get("temperature")
                if temperature is None:
                    continue

                humidity = reading.get("humidity")
                temperature = float(temperature)
                humidity = float(humidity) if humidity is not None else None
                success = self.store_temperature(device_name, temperature, humidity)
                if success:
                    cycle_success = True

        for device_name, reading in other_readings.items():
            temperature = reading.get("temperature")
            if temperature is None:
                continue

            humidity = reading.get("humidity")

            success = self.store_temperature(device_name, temperature, humidity)
            if success:
                cycle_success = True

        return cycle_success

    def _update_status(
        self, consecutive_failures: int = 0, successful_reading: bool = False
    ):
        """Update the daemon status file for monitoring."""
        try:
            current_time = datetime.now()
            uptime = (current_time - self.start_time).total_seconds()

            self.status.update(
                {
                    "running": self.running,
                    "last_update": current_time.isoformat(),
                    "iteration_counter": self.iteration_counter,
                    "consecutive_failures": consecutive_failures,
                    "uptime_seconds": int(uptime),
                    "pid": os.getpid(),
                }
            )

            if successful_reading:
                self.status["last_successful_reading"] = current_time.isoformat()
                self.last_successful_reading = current_time

            # Write status to file
            with open(self.status_file, "w", encoding="utf-8") as f:
                json.dump(self.status, f, indent=2, ensure_ascii=False)

        except Exception as e:
            logger.error(f"Failed to update status file: {e}")

    def _signal_handler(self, signum, frame):
        """Handle shutdown signals gracefully."""
        logger.info(f"Received signal {signum}, shutting down gracefully...")
        self.running = False
        # Update status to indicate shutdown
        self.status["running"] = False
        self._update_status()

    def _calculate_retry_delay(self) -> int:
        """Calculate exponential backoff delay with jitter for rate limiting."""
        if self.rate_limit_retry_count == 0:
            return self.base_retry_interval

        # Exponential backoff: base * (2^retry_count) with max cap
        delay = min(
            self.base_retry_interval * (2**self.rate_limit_retry_count),
            self.max_retry_interval,
        )

        # Add jitter (±25%) to avoid thundering herd
        jitter = delay * 0.25
        delay = delay + random.uniform(-jitter, jitter)

        return int(max(delay, self.base_retry_interval))

    def _handle_rate_limit_error(self, context: str = "API call") -> bool:
        """Handle rate limiting with exponential backoff."""
        self.rate_limit_retry_count += 1
        retry_delay = self._calculate_retry_delay()
        self.last_rate_limit_time = datetime.now()

        # Update status with retry information
        self.status["rate_limit_retry_count"] = self.rate_limit_retry_count
        self.status["next_retry_interval"] = retry_delay
        self._update_status()

        logger.warning(
            f"Rate limit error during {context}. "
            f"Retry #{self.rate_limit_retry_count}, waiting {retry_delay} seconds. "
            f"Next attempt at {(datetime.now().timestamp() + retry_delay)}"
        )

        # Check if we've hit the maximum retry interval (24 hours)
        if retry_delay >= self.max_retry_interval:
            logger.critical(
                f"Reached maximum retry interval of {self.max_retry_interval} seconds (24 hours). "
                f"API rate limiting may be severe."
            )

        # Sleep for the calculated delay
        time.sleep(retry_delay)
        return True

    def _reset_rate_limit_state(self):
        """Reset rate limiting state after successful API call."""
        if self.rate_limit_retry_count > 0:
            logger.info(
                f"API call successful after {self.rate_limit_retry_count} rate limit retries"
            )
            self.rate_limit_retry_count = 0
            self.status["rate_limit_retry_count"] = 0
            self.status["next_retry_interval"] = None
            self._update_status()

    def _validate_temperature(
        self, device_name: str, temperature: Optional[float]
    ) -> bool:
        if temperature is None:
            logger.warning("No temperature reading from %s", device_name)
            return False

        temperature = float(temperature)

        if not (-50 <= temperature <= 100):
            logger.warning(
                "Invalid temperature reading from %s: %s°C",
                device_name,
                temperature,
            )
            return False

        return True

    def _validate_humidity(self, device_name: str, humidity: Optional[float]) -> bool:
        if humidity is None:
            return True

        humidity = float(humidity)

        if not (0 <= humidity <= 100):
            logger.warning(
                "Invalid humidity reading from %s: %s%%",
                device_name,
                humidity,
            )
            return False

        return True

    def get_device_status(
        self, device_name: str
    ) -> Optional[Dict[str, Optional[float]]]:
        """Get a validated status payload for a configured device."""
        device_config = self.devices.get(device_name)
        if not device_config:
            logger.error("Device %s not found", device_name)
            return None

        device_type = device_config.get("device_type")
        identifier = device_config.get("identifier")

        if not device_type:
            logger.error("Device %s has no configured device type", device_name)
            return None

        if device_type in self.HOST_COLLECTED_DEVICE_TYPES:
            logger.info(
                "Skipping host-collected device %s during daemon polling",
                device_name,
            )
            return None

        if not identifier:
            logger.error("Device %s has no configured identifier", device_name)
            return None

        service = self._get_service(device_type)
        if service is None:
            logger.error("No service available for device type %s", device_type)
            return None

        max_attempts = 3 if device_type == "switchbot" else 1

        for attempt in range(max_attempts):
            try:
                status = service.get_device_status(identifier)
                if status is None:
                    logger.warning("No device status returned from %s", device_name)
                    return None

                temperature = status.get("temperature")
                humidity = status.get("humidity")

                if not self._validate_temperature(device_name, temperature):
                    return None

                if not self._validate_humidity(device_name, humidity):
                    return None

                if device_type == "switchbot" and attempt > 0:
                    self._reset_rate_limit_state()

                return {
                    "temperature": temperature,
                    "humidity": humidity,
                }

            except Exception as exc:
                error_str = str(exc).lower()

                if device_type == "switchbot" and (
                    "429" in str(exc) or "rate limit" in error_str
                ):
                    if attempt < max_attempts - 1:
                        logger.warning(
                            "Rate limit during status reading for %s (attempt %s/%s)",
                            device_name,
                            attempt + 1,
                            max_attempts,
                        )
                        self._handle_rate_limit_error(
                            f"status reading for {device_name}"
                        )
                        continue

                    logger.error(
                        "Failed to get status from %s after %s attempts due to rate limiting",
                        device_name,
                        max_attempts,
                    )
                    return None

                if device_type == "switchbot" and (
                    "401" in str(exc) or "authentication" in error_str
                ):
                    logger.warning(
                        "Authentication error for %s - service will handle retry",
                        device_name,
                    )
                    return None

                logger.error("Error reading status from %s: %s", device_name, exc)
                return None

        return None

    def get_temperature(self, device_name) -> Optional[float]:
        status = self.get_device_status(device_name)
        if not status:
            return None
        return status.get("temperature")

    def get_humidity(self, device_name) -> Optional[float]:
        status = self.get_device_status(device_name)
        if not status:
            return None
        return status.get("humidity")

    def store_temperature(
        self, device_name: str, temperature: float, humidity: Optional[float]
    ) -> bool:
        """Store temperature reading in database with error handling and validation."""
        try:
            # Import here to avoid circular import issues
            from django.db import transaction

            from homepage.models import Temperature

            # Validate inputs
            if not isinstance(temperature, (int, float)):
                logger.error(
                    f"Invalid temperature type for {device_name}: {type(temperature)}"
                )
                return False

            if humidity is not None and not isinstance(humidity, (int, float)):
                logger.error(
                    f"Invalid humidity type for {device_name}: {type(humidity)}"
                )
                return False

            device_config = self.devices.get(device_name, {})
            location = device_config.get("location", "Unknown")

            if location == "Unknown":
                logger.warning("Unknown device name: %s", device_name)

            # Use atomic transaction for data integrity
            with transaction.atomic():
                temperature_record = Temperature(
                    location=location,
                    temperature=temperature,
                    humidity=humidity,
                    timestamp=timezone.now(),
                )
                # Validate model before saving
                temperature_record.full_clean()
                temperature_record.save()

            logger.info(
                "Stored temperature %s°C for %s, humidity %s%%",
                temperature,
                location,
                humidity,
            )
            return True

        except Exception as e:
            logger.error(f"Failed to store temperature for {device_name}: {e}")
            return False

    def run(self):
        """Main daemon loop with comprehensive error handling."""
        logger.info(f"Starting temperature daemon with {self.interval}s interval")

        consecutive_failures = 0
        max_consecutive_failures = 5

        try:
            while self.running:
                self.iteration_counter += 1
                logger.info(f"--- Daemon iteration {self.iteration_counter} ---")

                # Check if we have devices, if not try to initialize them
                if not self.devices:
                    logger.warning(
                        "No devices available, attempting to re-initialize..."
                    )
                    try:
                        self._init_devices()
                        if not self.devices:
                            logger.warning(
                                "Device re-initialization failed, will retry next cycle"
                            )
                    except Exception as e:
                        logger.error(f"Error during device re-initialization: {e}")

                # Perform connectivity checks periodically (every 5 iterations or on first run)
                if self._has_devices_of_type("switchbot") and (
                    self.iteration_counter == 1 or self.iteration_counter % 5 == 0
                ):
                    logger.info("Performing SwitchBot connectivity checks...")
                    connectivity_results = self._perform_connectivity_checks()
                    connectivity_checked_at = datetime.now().isoformat()

                    # Update status with connectivity information
                    self.status["hub_connectivity"].update(connectivity_results)
                    self.status["hub_connectivity"][
                        "last_check"
                    ] = connectivity_checked_at

                    # Mirror connectivity state at the top-level status payload.
                    # This keeps dashboard consumers simple and backward-compatible.
                    self.status["switchbot_hub_ping"] = connectivity_results.get(
                        "hub_ping"
                    )
                    self.status["switchbot_api_connectivity"] = (
                        connectivity_results.get("api_connectivity")
                    )
                    self.status["switchbot_overall_connectivity"] = (
                        connectivity_results.get("overall_healthy")
                    )
                    self.status["switchbot_connectivity_last_check"] = (
                        connectivity_checked_at
                    )

                    # Log connectivity status
                    if not connectivity_results["overall_healthy"]:
                        logger.warning(
                            f"SwitchBot connectivity issues detected: "
                            f"Hub ping: {connectivity_results['hub_ping']}, "
                            f"API: {connectivity_results['api_connectivity']}"
                        )
                    else:
                        logger.info("SwitchBot connectivity: All systems healthy")

                cycle_success = False
                cycle_readings: Dict[str, Dict[str, Optional[float]]] = {}

                # Only try to collect data if we have devices
                if self.devices:
                    for device_name in self.devices.keys():
                        try:
                            device_status = self.get_device_status(device_name)

                            if device_status is not None:
                                cycle_readings[device_name] = {
                                    "temperature": device_status.get("temperature"),
                                    "humidity": device_status.get("humidity"),
                                }
                            else:
                                logger.warning(
                                    f"Skipping storage for {device_name} due to invalid reading"
                                )

                        except Exception as e:
                            logger.error(
                                f"Unexpected error processing {device_name}: {e}"
                            )

                    cycle_success = self._store_cycle_readings(cycle_readings)
                else:
                    logger.warning("No devices available for data collection")

                # Track consecutive failures
                if cycle_success:
                    consecutive_failures = 0
                elif not self.devices:
                    # Don't count device initialization failures as harshly
                    # since they're usually due to rate limiting and recoverable
                    logger.warning(
                        "No devices available - will retry initialization next cycle"
                    )
                else:
                    consecutive_failures += 1
                    logger.warning(f"Complete cycle failure #{consecutive_failures}")

                    if consecutive_failures >= max_consecutive_failures:
                        logger.critical(
                            f"Too many consecutive failures ({consecutive_failures}), stopping daemon"
                        )
                        self.running = False
                        break

                # Update status
                self._update_status(consecutive_failures, cycle_success)

                # Sleep between cycles
                if self.running:
                    time.sleep(self.interval)

        except KeyboardInterrupt:
            logger.info("Daemon interrupted by user")
        except Exception as e:
            logger.critical(f"Fatal error in daemon main loop: {e}")
        finally:
            self.running = False
            self.status["running"] = False
            self._update_status()
            logger.info("Temperature daemon stopped")


if __name__ == "__main__":
    daemon = TemperatureDaemon()
    daemon.run()
