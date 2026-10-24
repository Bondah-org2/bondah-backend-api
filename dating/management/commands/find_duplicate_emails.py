"""
List accounts whose emails differ only by upper and lower case.

Emails are stored in lowercase since Phase 12. Migration 0083 lowercased every
address it could; where two accounts would have ended up with the same address
it left both alone. Those pairs are listed here so a person can decide which
account to keep. Nothing is changed.

    python manage.py find_duplicate_emails
"""

from django.core.management.base import BaseCommand
from django.db.models import Count
from django.db.models.functions import Lower

from dating.models import User


class Command(BaseCommand):
    help = "List accounts whose emails differ only by case."

    def handle(self, *args, **options):
        clashes = (
            User.objects.annotate(lowered=Lower("email"))
            .values("lowered")
            .annotate(n=Count("id"))
            .filter(n__gt=1)
            .order_by("lowered")
        )
        found = 0
        for clash in clashes:
            found += 1
            rows = User.objects.annotate(lowered=Lower("email")).filter(lowered=clash["lowered"]).order_by("date_joined")
            self.stdout.write(clash["lowered"])
            for user in rows.only("id", "email", "date_joined", "last_login", "is_active"):
                self.stdout.write(
                    f"  id={user.pk} email={user.email} joined={user.date_joined:%Y-%m-%d} "
                    f"last_login={user.last_login or '-'} active={user.is_active}"
                )
        self.stdout.write(self.style.SUCCESS(f"{found} clash(es) found."))
