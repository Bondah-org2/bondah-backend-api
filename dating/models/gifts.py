from django.db import models

from .bondcoin import WalletTransaction
from .fields import MediaRefField
from .users import User


class GiftCategory(models.Model):
    """Gift categories (Charm, Treasure, Unique)"""

    name = models.CharField(max_length=50, unique=True)
    display_name = models.CharField(max_length=100)
    description = models.TextField(blank=True, null=True)
    icon_url = models.URLField(blank=True, null=True)
    is_active = models.BooleanField(default=True)
    # Order of the tabs in the app (Charm, Treasure, Unique)
    sort_order = models.PositiveSmallIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.display_name

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name_plural = "Gift Categories"


class VirtualGift(models.Model):
    """Virtual gifts that can be sent to users"""

    name = models.CharField(
        max_length=100, help_text="e.g., 'Rose Charm', 'Diamond Ring'"
    )
    # Stable key: seeded gifts are matched by it, and a gift without an
    # uploaded image falls back to the bundled static/gifts/<slug>.png.
    slug = models.SlugField(max_length=60, unique=True, null=True, blank=True)
    category = models.ForeignKey(
        GiftCategory, on_delete=models.CASCADE, related_name="gifts"
    )
    description = models.TextField(blank=True, null=True)

    # Uploaded image (r2:// reference, signed when rendered). Empty means the
    # bundled image for the slug is used.
    icon_url = MediaRefField(blank=True, null=True)

    # Pricing
    cost_bondcoins = models.PositiveIntegerField(help_text="Cost in Bondcoins")

    # Metadata
    is_popular = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    # Position inside its category in the app
    sort_order = models.PositiveSmallIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.name} ({self.cost_bondcoins} Bondcoins)"

    class Meta:
        ordering = ["category__sort_order", "sort_order", "cost_bondcoins"]
        indexes = [
            models.Index(fields=["category", "is_active"]),
        ]


class GiftTransaction(models.Model):
    """Track gifts sent between users"""

    STATUS_CHOICES = [
        ("sent", "Sent"),
        ("received", "Received"),
        ("failed", "Failed"),
    ]

    sender = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="gifts_sent"
    )
    recipient = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="gifts_received"
    )
    gift = models.ForeignKey(VirtualGift, on_delete=models.CASCADE)
    quantity = models.PositiveIntegerField(default=1)

    # Cost and payment
    total_cost = models.PositiveIntegerField(help_text="Total cost in Bondcoins")
    bondcoin_transaction = models.ForeignKey(
        WalletTransaction, on_delete=models.CASCADE
    )

    # Context (where the gift was sent)
    context_type = models.CharField(
        max_length=20,
        choices=[
            ("chat", "Chat Message"),
            ("profile", "Profile"),
            ("live_session", "Live Session"),
            ("general", "General"),
        ],
        default="general",
    )
    context_id = models.PositiveIntegerField(
        blank=True,
        null=True,
        help_text="ID of related object (chat, live session, etc.)",
    )

    # Status and metadata
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="sent")
    message = models.TextField(
        blank=True, null=True, help_text="Optional message with gift"
    )

    # Set once when the recipient converts this gift into coins.
    converted_at = models.DateTimeField(blank=True, null=True)
    converted_coins = models.PositiveIntegerField(blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.sender.name} → {self.recipient.name}: {self.gift.name}"

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["sender", "created_at"]),
            models.Index(fields=["recipient", "created_at"]),
            models.Index(fields=["context_type", "context_id"]),
        ]
