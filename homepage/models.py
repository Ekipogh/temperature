from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class Location(models.Model):
    """Model to store unique locations for devices and temperature readings."""

    name = models.CharField(
        max_length=100,
        unique=True,
        help_text="Unique name for the location (e.g., 'Living Room')",
    )
    icon = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        help_text="Optional icon name for the location (e.g., 'living_room_icon')",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Device(models.Model):
    """Simple device configuration model."""

    IDENTIFIER_REQUIRED_DEVICE_TYPES = ["switchbot", "govee", "ruuvi"]

    DEVICE_TYPES = [
        ("switchbot", "SwitchBot Meter"),
        ("govee", "Govee Thermometer"),
        ("ruuvi", "Ruuvi Sensor"),
        ("manual", "Manual Entry"),
    ]

    name = models.CharField(
        max_length=100,
        help_text="Friendly name for the device (e.g., 'Living Room Sensor')",
    )
    location = models.ForeignKey(
        Location,
        on_delete=models.PROTECT,
        related_name="devices",
        help_text="Location where the device is placed",
    )
    device_type = models.CharField(
        max_length=20, choices=DEVICE_TYPES, default="switchbot"
    )
    mac_address = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        unique=True,
        help_text="BLE MAC address or device identifier (required for SwitchBot, Govee, and Ruuvi devices)",
    )
    is_active = models.BooleanField(
        default=True, help_text="Whether to monitor this device"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    
    colour = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        help_text="Optional hex color code for the device (e.g., '#FF5733')",
    )

    class Meta:
        ordering = ["location", "name"]

    def __str__(self):
        return f"{self.name} ({self.location})"

    def clean(self):
        """Basic validation."""
        if self.name:
            self.name = self.name.strip()

        if self.mac_address:
            # Simple MAC address cleanup - remove spaces and convert to uppercase
            self.mac_address = self.mac_address.replace(" ", "").upper()

        # Validate that MAC address is provided for device types that require it
        if self.device_type in self.IDENTIFIER_REQUIRED_DEVICE_TYPES:
            if not self.mac_address:
                raise ValidationError(
                    f"{self.device_type} devices require a MAC address or device identifier"
                )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class Temperature(models.Model):
    """Temperature readings from devices."""

    # Index for time-based queries
    timestamp = models.DateTimeField(db_index=True)
    device = models.ForeignKey(
        Device,
        on_delete=models.CASCADE,
        related_name="temperature_readings",
        help_text="Device that recorded this temperature",
    )
    temperature = models.FloatField(
        validators=[
            MinValueValidator(-50.0, message="Temperature cannot be below -50°C"),
            MaxValueValidator(70.0, message="Temperature cannot be above 70°C"),
        ],
        help_text="Temperature in Celsius",
    )
    humidity = models.FloatField(
        null=True,
        blank=True,
        validators=[
            MinValueValidator(0.0, message="Humidity cannot be below 0%"),
            MaxValueValidator(100.0, message="Humidity cannot be above 100%"),
        ],
        help_text="Relative humidity percentage",
    )

    class Meta:
        # Composite index for common query patterns
        indexes = [
            models.Index(fields=["device", "timestamp"]),
            # Different order for different queries
            models.Index(fields=["timestamp", "device"]),
        ]
        ordering = ["-timestamp"]  # Default ordering by newest first
        verbose_name = "Temperature Reading"
        verbose_name_plural = "Temperature Readings"

    def clean(self):
        """Custom validation logic."""
        super().clean()

        # Additional validation
        if getattr(self, "device", None) is None:
            raise ValidationError("Device is required")

    def save(self, *args, **kwargs):
        """Override save to ensure validation."""
        self.full_clean()  # Ensures all validators run
        super().save(*args, **kwargs)

    def __str__(self):
        humidity_str = (
            f", {self.humidity}% humidity" if self.humidity is not None else ""
        )
        return f"{self.device.name} ({self.location}) - {self.temperature}°C{humidity_str} at {self.timestamp}"

    @property
    def location(self):
        """Get location through device relationship."""
        return self.device.location

    @property
    def temperature_fahrenheit(self):
        """Convert temperature to Fahrenheit."""
        return (self.temperature * 9 / 5) + 32
