"""Coin packages at $3 a coin (user decision 2026-12-18).

Sold: 5, 10, 20, 30, 50 and 100 coins. Store product IDs stay
bondah_coins_<amount> on both stores, so 10, 30, 50 and 100 keep the Google
Play products that already exist (only their price changes in Play Console);
5 and 20 are new. Larger packages are deactivated, not deleted, so old
ledger rows and purchases keep their reference. price_usd is a reference only:
the app always shows the store's localized price.
"""

from decimal import Decimal

from django.db import migrations

COIN_PRICE_USD = Decimal("3.00")
PACKAGES = [5, 10, 20, 30, 50, 100]
POPULAR = 20


def seed(apps, schema_editor):
    BondcoinPackage = apps.get_model("dating", "BondcoinPackage")
    product_ids = []
    for amount in PACKAGES:
        product_id = f"bondah_coins_{amount}"
        product_ids.append(product_id)
        BondcoinPackage.objects.update_or_create(
            apple_product_id=product_id,
            defaults={
                "name": f"{amount} BondCoins",
                "google_product_id": product_id,
                "bondcoin_amount": amount,
                "price_usd": COIN_PRICE_USD * amount,
                "is_popular": amount == POPULAR,
                "is_active": True,
            },
        )
    BondcoinPackage.objects.exclude(apple_product_id__in=product_ids).update(
        is_active=False, is_popular=False
    )


class Migration(migrations.Migration):
    dependencies = [
        ("dating", "0098_direct_store_purchases"),
    ]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
