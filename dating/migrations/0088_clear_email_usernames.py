from django.db import migrations
from django.db.models import F


def clear_email_usernames(apps, schema_editor):
    # Sign-up used to copy the email into the public username. Clear those so
    # the address isn't shown and bondmakers can pick a real username.
    User = apps.get_model("dating", "User")
    User.objects.filter(username=F("email")).update(username=None)


class Migration(migrations.Migration):
    dependencies = [("dating", "0087_emailverification_send_tracking")]

    operations = [migrations.RunPython(clear_email_usernames, migrations.RunPython.noop)]
