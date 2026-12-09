# Data.bandwidth becomes free text so admins can add custom sizes.
# Written by hand: the pending DepositRecord.reference change is still intentionally left out.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0020_network_and_plan_switches'),
    ]

    operations = [
        migrations.AlterField(
            model_name='data',
            name='bandwidth',
            field=models.CharField(max_length=30),
        ),
    ]
