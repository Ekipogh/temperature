import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("homepage", "0014_temperature_device_relationship"),
    ]

    operations = [
        migrations.AlterField(
            model_name="device",
            name="location",
            field=models.ForeignKey(
                help_text="Location where the device is placed",
                on_delete=django.db.models.deletion.PROTECT,
                related_name="devices",
                to="homepage.location",
            ),
        ),
    ]