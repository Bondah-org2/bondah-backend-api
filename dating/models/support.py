"""A bondmaker's conversation with Team Bondah.

The messages live in an ordinary Chat (type "support") between the bondmaker
and the shared Team Bondah account, so sync, receipts and pushes are the same
as everywhere else. These tables hold what only the admin team needs.
"""

from django.conf import settings
from django.db import models


class SupportThread(models.Model):
    STATUS = (("open", "Open"), ("resolved", "Resolved"))

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="support_thread")
    chat = models.OneToOneField("Chat", on_delete=models.CASCADE, related_name="support_thread")
    status = models.CharField(max_length=10, choices=STATUS, default="open")
    # When the oldest message Team Bondah hasn't answered was sent
    waiting_since = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"Support thread of user {self.user_id}"


class SupportReply(models.Model):
    """Which team member wrote a Team Bondah message. Never shown in the app."""

    message = models.OneToOneField("Message", on_delete=models.CASCADE, related_name="support_reply")
    admin = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="support_replies"
    )
