from django.db import migrations, models


class Migration(migrations.Migration):
    """The swipe deck filters on date of birth for its age range."""

    dependencies = [("dating", "0089_more_app_languages")]

    operations = [
        migrations.AlterField(
            model_name="user",
            name="date_of_birth",
            field=models.DateField(blank=True, db_index=True, null=True),
        ),
    ]
