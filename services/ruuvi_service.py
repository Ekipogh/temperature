import asyncio
import logging
import os
import random
from typing import Dict, Optional

try:
    from bleak import BleakScanner
except ImportError:  # pragma: no cover - exercised only when dependency is missing
    BleakScanner = None


logger = logging.getLogger(__name__)

RUUVI_COMPANY_ID = 0x0499


def _normalize_identifier(identifier: str) -> str:
    return identifier.replace(" ", "").upper()


def decode_ruuvi_manufacturer_data(payload: bytes) -> Optional[Dict[str, float]]:
    """Decode supported Ruuvi manufacturer payloads from BLE advertisements."""
    if not payload:
        return None

    data_format = payload[0]

    if data_format == 5 and len(payload) >= 7:
        temperature_raw = int.from_bytes(payload[1:3], byteorder="big", signed=True)
        humidity_raw = int.from_bytes(payload[3:5], byteorder="big", signed=False)
        pressure_raw = int.from_bytes(payload[5:7], byteorder="big", signed=False)

        temperature = round(temperature_raw * 0.005, 2)
        humidity = round(humidity_raw * 0.0025, 2)
        pressure = round(pressure_raw + 50000, 2)

        return {
            "data_format": 5,
            "temperature": temperature,
            "humidity": humidity,
            "pressure": pressure,
        }

    if data_format == 3 and len(payload) >= 5:
        humidity = round(payload[1] / 2, 2)

        signed_temperature = payload[2] & 0x7F
        temperature = float(signed_temperature) + (payload[3] / 100)
        if payload[2] & 0x80:
            temperature *= -1

        pressure = round(int.from_bytes(payload[4:6], byteorder="big") + 50000, 2)

        return {
            "data_format": 3,
            "temperature": round(temperature, 2),
            "humidity": humidity,
            "pressure": pressure,
        }

    logger.warning("Unsupported Ruuvi data format: %s", data_format)
    return None


class RuuviService:
    """Service for reading Ruuvi temperature and humidity over BLE advertisements."""

    def __init__(self):
        self.scan_timeout = float(os.getenv("RUUVI_SCAN_TIMEOUT", "8"))
        self.bluetooth_adapter = os.getenv("RUUVI_BLE_DEVICE")

    async def _scan_for_device(self, identifier: str) -> Optional[Dict[str, float]]:
        if BleakScanner is None:
            raise RuntimeError(
                "bleak is required for Ruuvi support but is not installed"
            )

        normalized_identifier = _normalize_identifier(identifier)

        discover_kwargs = {
            "timeout": self.scan_timeout,
            "return_adv": True,
            "scanning_mode": "passive",
        }
        if self.bluetooth_adapter:
            discover_kwargs["adapter"] = self.bluetooth_adapter

        discovered_devices = await BleakScanner.discover(**discover_kwargs)
        logger.debug("Ruuvi BLE discover returned %s devices", len(discovered_devices))

        for device, advertisement_data in discovered_devices.values():
            address = _normalize_identifier(device.address)
            if address != normalized_identifier:
                continue
            logger.debug("Ruuvi device %s discovered", identifier)
            manufacturer_data = advertisement_data.manufacturer_data or {}
            ruuvi_payload = manufacturer_data.get(RUUVI_COMPANY_ID)
            if not ruuvi_payload:
                logger.warning(
                    "Found Ruuvi device %s but advertisement did not include Ruuvi payload",
                    identifier,
                )
                return None

            decoded_payload = decode_ruuvi_manufacturer_data(bytes(ruuvi_payload))
            if decoded_payload is None:
                return None

            decoded_payload["rssi"] = (
                advertisement_data.rssi if advertisement_data.rssi is not None else 0
            )
            decoded_payload["address"] = address
            logger.debug(
                "Decoded Ruuvi payload for %s: %s", identifier, decoded_payload
            )
            return decoded_payload

        logger.warning("Ruuvi device %s not found during BLE scan", identifier)
        return None

    def get_device_status(self, mac_address: str) -> Optional[Dict]:
        try:
            return asyncio.run(self._scan_for_device(mac_address))
        except Exception as exc:
            logger.error("Error reading Ruuvi status from %s: %s", mac_address, exc)
            return None

    def get_temperature(self, mac_address: str) -> Optional[float]:
        status = self.get_device_status(mac_address)
        logger.debug("get_temperature:status: %s", status)
        if not status:
            return None
        return status.get("temperature")

    def get_humidity(self, mac_address: str) -> Optional[float]:
        status = self.get_device_status(mac_address)
        logger.debug("get_humidity:status: %s", status)
        if not status:
            return None
        return status.get("humidity")


class PreProdRuuviService(RuuviService):
    """Pre-production service that returns random data for testing."""

    def get_temperature(self, mac_address: str) -> Optional[float]:
        return round(random.uniform(18.0, 25.0), 2)

    def get_humidity(self, mac_address: str) -> Optional[float]:
        return round(random.uniform(30.0, 60.0), 2)

    def get_device_status(self, mac_address: str) -> Optional[Dict]:
        return {
            "temperature": self.get_temperature(mac_address),
            "humidity": self.get_humidity(mac_address),
            "battery": random.randint(70, 100),
            "data_format": 5,
            "address": _normalize_identifier(mac_address),
        }


def get_ruuvi_service() -> RuuviService:
    """Factory function to get the appropriate Ruuvi service based on environment."""
    is_preprod = os.getenv("ENVIRONMENT", "production").lower() == "preprod"

    if is_preprod:
        logger.info("Using pre-production Ruuvi service")
        return PreProdRuuviService()

    logger.info("Using production Ruuvi service")
    return RuuviService()
