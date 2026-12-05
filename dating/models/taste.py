"""What a love seeker is drawn to, learned from their love and pass taps.

A love tap counts as love even when the match request never went out (no
coins, daily limit, the person stopped being visible) or was undone later:
the tap itself is the signal. The engine lives in
dating/services/taste_engine.py.
"""

from django.conf import settings
from django.db import models


class LoveSignal(models.Model):
    """One seeker's latest feeling about one profile. Love wins over a later pass."""

    KINDS = (("love", "Love"), ("pass", "Pass"))
    OUTCOMES = (
        ("sent", "Match request sent"),
        ("passed", "Passed"),
        ("insufficient_coins", "Not enough coins"),
        ("swipe_limit", "Daily swipe limit"),
        ("not_visible", "Not visible under a bondmaker"),
        ("failed", "Request refused"),
        ("undone", "Undone"),
    )

    seeker = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="love_signals"
    )
    target = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="love_signals_received"
    )
    kind = models.CharField(max_length=4, choices=KINDS)
    outcome = models.CharField(max_length=20, choices=OUTCOMES)
    taps = models.PositiveSmallIntegerField(default=1)
    # The target's profile features when tapped, so learning survives edits.
    features = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["seeker", "target"], name="uniq_love_signal_pair"),
        ]
        indexes = [
            models.Index(fields=["seeker", "-updated_at"], name="love_signal_seeker_recent"),
            models.Index(fields=["target", "kind", "-updated_at"], name="love_signal_target_kind"),
        ]

    def __str__(self):
        return f"{self.seeker_id} {self.kind} {self.target_id} ({self.outcome})"


class TasteProfile(models.Model):
    """Learned feature weights for one seeker, rebuilt from their recent signals."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="taste_profile"
    )
    # feature key ("trait:kind", "goal:marriage", "age:25-29") -> weight, about -3..3
    weights = models.JSONField(default=dict, blank=True)
    loves = models.PositiveIntegerField(default=0)
    passes = models.PositiveIntegerField(default=0)
    # 0..1: how much the learned weights can be trusted (grows with signals).
    confidence = models.FloatField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"taste {self.user_id} ({self.loves} loves, {self.passes} passes)"
