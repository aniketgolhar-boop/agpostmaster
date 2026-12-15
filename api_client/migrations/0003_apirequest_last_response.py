from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api_client", "0002_collection_parent"),
    ]

    operations = [
        migrations.AddField(
            model_name="apirequest",
            name="last_response",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
