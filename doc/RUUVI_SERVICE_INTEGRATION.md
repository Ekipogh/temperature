# Ruuvi Service Integration

This document describes the Ruuvi temperature and humidity integration as a host-side BLE collector.

## Overview

Ruuvi support is implemented with:

- `services/ruuvi_service.py` for BLE advertisement reads
- `scripts/ruuvi_collector.py` for host-side polling and database writes
- `ruuvi` devices use the existing `mac_address` field as their BLE identifier
- Readings are stored in the existing `Temperature` model, so dashboard and history APIs continue to work without schema changes
- The Docker `temperature_daemon.py` skips `ruuvi` devices entirely

## Service Behavior

The Ruuvi host collector uses bounded BLE advertisement scanning instead of a long-running stream.

- Each poll cycle performs a short scan
- The scan filters by the configured Ruuvi MAC address
- The service decodes Ruuvi manufacturer payloads from BLE advertisements
- The current implementation supports data format 5 and legacy data format 3 payloads

This keeps BLE collection on the Windows host, where the Bluetooth adapter is actually available.

## Configuration

Ruuvi devices are created through the device management UI and collected by the host-side script.

- `Device Type`: `Ruuvi Sensor`
- `Device Identifier`: BLE MAC address of the sensor
- `Location`: used directly for the stored `Temperature.location` value

Optional environment variables:

```env
RUUVI_SCAN_TIMEOUT=8
RUUVI_BLE_DEVICE=
```

- `RUUVI_SCAN_TIMEOUT`: scan duration in seconds for each daemon poll cycle
- `RUUVI_BLE_DEVICE`: optional BLE adapter override for hosts with multiple adapters

## Pre-production Behavior

When `ENVIRONMENT=preprod`, the host collector uses `PreProdRuuviService`.

- Returns random temperature values between `18.0` and `25.0`
- Returns random humidity values between `30.0` and `60.0`
- Allows UI and daemon validation without nearby hardware

## Operational Notes

- Ruuvi collection is intentionally decoupled from the Docker daemon on Windows hosts
- If a Ruuvi sensor is temporarily out of range, the daemon logs the miss and continues the next cycle
- Manual refresh in the web view remains SwitchBot-specific in this iteration; Ruuvi collection happens through the host collector

## Testing Focus

The current test coverage verifies:

- Device model validation for `ruuvi`
- The Docker daemon ignores Ruuvi devices
- The host collector owns Ruuvi persistence
- Existing SwitchBot collection behavior remains intact
