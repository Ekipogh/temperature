import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import Dict, Optional

from dotenv import load_dotenv

import django
from django.utils import timezone

load_dotenv(Path(__file__).parent.parent / ".env")

project_dir = Path(__file__).parent.parent
sys.path.append(str(project_dir))

database_path = os.getenv(
    "RUUVI_DJANGO_DB_PATH", str(project_dir / "data" / "db.sqlite3")
)
os.environ["DATABASE_PATH"] = database_path
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "temperature.settings")
django.setup()

from homepage.models import Device, Temperature
from services.ruuvi_service import get_ruuvi_service

log_level = os.getenv("RUUVI_LOG_LEVEL", "INFO").upper()

logging.basicConfig(
    level=getattr(logging, log_level, logging.INFO),
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.FileHandler("ruuvi_service.log"), logging.StreamHandler()],
)
logger = logging.getLogger(__name__)


class RuuviCollector:
    """Host-side collector for Ruuvi BLE devices."""

    def __init__(self):
        self.running = True
        self.interval = int(os.getenv("RUUVI_POLL_INTERVAL", "300"))
        self.status_file = Path(
            os.getenv(
                "RUUVI_STATUS_FILE",
                Path(__file__).parent.parent / "data" / "ruuvi_status.json",
            )
        )
        self.pid_file = Path(
            os.getenv(
                "RUUVI_PID_FILE",
                Path(__file__).parent.parent / "data" / "ruuvi_service.pid",
            )
        )
        self.service = get_ruuvi_service()
        self.devices = {}
        self.status = {
            "status": "starting",
            "last_update": None,
            "last_successful_reading": None,
            "error": None,
            "device_count": 0,
            "pid": os.getpid(),
        }

        self.status_file.parent.mkdir(parents=True, exist_ok=True)
        self.pid_file.parent.mkdir(parents=True, exist_ok=True)
        self.pid_file.write_text(str(os.getpid()), encoding="utf-8")

        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

        self._init_devices()
        self._write_status("initialized")

    def _signal_handler(self, signum, frame):
        logger.info("Received signal %s, stopping Ruuvi collector", signum)
        self.running = False
        self._write_status("stopped")

    def _init_devices(self) -> None:
        self.devices = {
            f"device_{device.pk}": {
                "identifier": device.mac_address,
                "location": device.location,
                "name": device.name,
            }
            for device in Device.objects.filter(is_active=True, device_type="ruuvi")
            if device.mac_address
        }
        self.status["device_count"] = len(self.devices)
        logger.info("Configured %s Ruuvi devices", len(self.devices))

    def _write_status(self, state: str, error: Optional[str] = None) -> None:
        self.status["status"] = state
        self.status["last_update"] = timezone.now().isoformat()
        self.status["error"] = error
        with open(self.status_file, "w", encoding="utf-8") as status_file:
            import json

            json.dump(self.status, status_file, indent=2, ensure_ascii=False)

    def _store_reading(
        self, device_key: str, temperature: float, humidity: Optional[float]
    ) -> bool:
        device_config = self.devices.get(device_key)
        if not device_config:
            return False

        device = Device.objects.filter(
            mac_address=device_config.get("identifier")
        ).first()
        if not device:
            logger.warning(
                "Unknown device name: %s", device_config.get("name", "Unknown")
            )
            return False

        try:
            record = Temperature(
                timestamp=timezone.now(),
                device=device,
                temperature=temperature,
                humidity=humidity,
            )
            record.full_clean()
            record.save()
            self.status["last_successful_reading"] = timezone.now().isoformat()
            return True
        except Exception as exc:
            logger.error("Failed to store Ruuvi reading for %s: %s", device_key, exc)
            return False

    def collect_once(self) -> bool:
        self._init_devices()
        cycle_success = False

        for device_key, device_config in self.devices.items():
            identifier = device_config.get("identifier")
            if not identifier:
                continue

            status = self.service.get_device_status(identifier)
            logger.debug("get_temperature:status: %s", status)
            logger.debug("get_humidity:status: %s", status)
            if not status:
                logger.warning("No Ruuvi status returned for %s", device_config["name"])
                continue

            temperature = status.get("temperature")
            humidity = status.get("humidity")

            if temperature is None:
                logger.warning(
                    "No Ruuvi temperature reading returned for %s",
                    device_config["name"],
                )
                continue

            if self._store_reading(device_key, float(temperature), humidity):
                cycle_success = True

        return cycle_success

    def run(self) -> None:
        logger.info("Starting Ruuvi collector with %ss interval", self.interval)

        while self.running:
            try:
                cycle_success = self.collect_once()
                self._write_status("running")
                if not cycle_success and self.devices:
                    logger.warning("No Ruuvi readings stored in this cycle")
            except Exception as exc:
                logger.error("Ruuvi collector cycle failed: %s", exc)
                self._write_status("error", str(exc))

            if self.running:
                time.sleep(self.interval)

        self._write_status("stopped")


if __name__ == "__main__":
    RuuviCollector().run()
