from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("dating", "0088_clear_email_usernames")]

    operations = [
        migrations.AlterField(
            model_name="user",
            name="preferred_language",
            field=models.CharField(
                choices=[
                    ("en", "English"),
                    ("ar", "Arabic"),
                    ("es", "Spanish"),
                    ("fr", "French"),
                    ("pt", "Portuguese"),
                    ("yo", "Yoruba"),
                    ("ig", "Igbo"),
                    ("ha", "Hausa"),
                    ("sw", "Swahili"),
                    ("hi", "Hindi"),
                    ("zh", "Chinese (Simplified)"),
                ],
                default="en",
                help_text="User's preferred app language",
                max_length=10,
            ),
        ),
    ]
