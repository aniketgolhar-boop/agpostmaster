from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("api_client", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="collection",
            name="parent",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="subfolders",
                to="api_client.collection",
            ),
        ),
    ]
