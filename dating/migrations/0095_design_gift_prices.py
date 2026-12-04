"""Correct the Treasure and Unique prices, which were seeded from an unreadable design.

A gift whose price an admin has already changed is left alone.
"""

from django.db import migrations

# slug: (seeded price, design price)
PRICES = {
    "gold-bar": (85, 30),
    "pearl": (60, 35),
    "crown": (90, 50),
    "ruby": (80, 30),
    "sapphire-gem": (70, 35),
    "emerald-gem": (80, 50),
    "golden-watch": (120, 50),
    "diamond-ring": (180, 150),
    "private-jet": (300, 200),
    "black-diamond": (240, 300),
    "love-castle": (220, 200),
    "golden-globe": (250, 200),
    "heart-compass": (230, 250),
}


def correct_prices(apps, schema_editor):
    VirtualGift = apps.get_model("dating", "VirtualGift")
    for slug, (seeded, designed) in PRICES.items():
        VirtualGift.objects.filter(slug=slug, cost_bondcoins=seeded).update(cost_bondcoins=designed)


class Migration(migrations.Migration):
    dependencies = [
        ("dating", "0094_support_chat"),
    ]

    operations = [migrations.RunPython(correct_prices, migrations.RunPython.noop)]
