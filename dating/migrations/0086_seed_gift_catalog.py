"""Seed the gift catalog designed for the app's gift sheet.

Idempotent and non-destructive: categories are matched by name and gifts by
slug (or, for rows made before slugs existed, by name inside the category).
Rows that already exist only get their missing slug or sort order filled in;
prices, names and availability set by an admin are never overwritten.
"""

from django.db import migrations

CATEGORIES = [
    ("charm", "Charm", 0),
    ("treasure", "Treasure", 1),
    ("unique", "Unique", 2),
]

GIFTS = {
    "charm": [
        ("rose-charm", "Rose Charm", 10),
        ("heart-charm", "Heart Charm", 15),
        ("moon-charm", "Moon Charm", 15),
        ("wings-charm", "Wings Charm", 10),
        ("champagne-bottle", "Champagne Bottle", 10),
        ("rose-bouquet", "Rose Bouquet", 20),
        ("treasure-chest", "Treasure Chest", 20),
        ("royal-chair", "Royal Chair", 25),
    ],
    "treasure": [
        ("gold-bar", "Gold Bar", 85),
        ("pearl", "Pearl", 60),
        ("crown", "Crown", 90),
        ("ruby", "Ruby", 80),
        ("sapphire-gem", "Sapphire Gem", 70),
        ("emerald-gem", "Emerald Gem", 80),
        ("golden-watch", "Golden Watch", 120),
        ("crystal-swan", "Crystal Swan", 85),
    ],
    "unique": [
        ("diamond-ring", "Diamond Ring", 180),
        ("private-jet", "Private Jet", 300),
        ("yacht", "Yacht", 200),
        ("black-diamond", "Black Diamond", 240),
        ("love-castle", "Love Castle", 220),
        ("golden-globe", "Golden Globe", 250),
        ("golden-bracelet", "Golden Bracelet", 200),
        ("heart-compass", "Heart Compass", 230),
    ],
}


def seed(apps, schema_editor):
    GiftCategory = apps.get_model("dating", "GiftCategory")
    VirtualGift = apps.get_model("dating", "VirtualGift")

    for name, display_name, order in CATEGORIES:
        category = GiftCategory.objects.filter(name__iexact=name).first()
        if category is None:
            category = GiftCategory.objects.create(
                name=name, display_name=display_name, sort_order=order
            )
        elif category.sort_order != order:
            category.sort_order = order
            category.save(update_fields=["sort_order"])

        for position, (slug, gift_name, price) in enumerate(GIFTS[name]):
            if VirtualGift.objects.filter(slug=slug).exists():
                continue
            legacy = VirtualGift.objects.filter(
                category=category, name__iexact=gift_name, slug__isnull=True
            ).first()
            if legacy is not None:
                legacy.slug = slug
                legacy.sort_order = position
                legacy.save(update_fields=["slug", "sort_order"])
                continue
            VirtualGift.objects.create(
                slug=slug,
                name=gift_name,
                category=category,
                cost_bondcoins=price,
                sort_order=position,
                is_active=True,
            )


class Migration(migrations.Migration):
    dependencies = [
        ("dating", "0085_gift_catalog_fields"),
    ]

    # Reversing keeps the rows: sent gifts point at them.
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
