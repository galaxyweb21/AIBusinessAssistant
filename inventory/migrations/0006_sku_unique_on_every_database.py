"""One SKU per business, enforced on every database (the old conditional constraint is not created on MySQL).

Before adding it, empty SKUs become "no SKU" (NULL) and any real duplicates stop the migration with a list of what to
rename, instead of a database error.
"""
from django.db import migrations, models
from django.db.models import Count

from accounts.migration_ops import AddConstraintIfMissing


def clean_and_check(apps, schema_editor):
    Inventory = apps.get_model("inventory", "Inventory")
    Inventory.objects.filter(sku="").update(sku=None)
    dupes = (Inventory.objects.filter(sku__isnull=False).values("business_id", "sku")
             .annotate(n=Count("id")).filter(n__gt=1).order_by("business_id", "sku"))
    found = list(dupes[:20])
    if found:
        lines = []
        for d in found:
            names = ", ".join(f"#{i} {n}" for i, n in Inventory.objects.filter(business_id=d["business_id"], sku=d["sku"]).values_list("id", "product_name")[:5])
            lines.append(f"  business {d['business_id']}, SKU '{d['sku']}': {names}")
        raise RuntimeError(
            "Cannot make SKUs unique yet: these products share a SKU inside one business. Give each a different SKU "
            "(Inventory -> edit product) or clear the SKU of the extras, then run migrate again.\n" + "\n".join(lines)
        )


class Migration(migrations.Migration):

    dependencies = [
        ("business", "0001_initial"),
        ("catalog", "0001_initial"),
        ("inventory", "0005_inventorystockhistory_stockhist_biz_created_idx"),
    ]

    operations = [
        migrations.RunPython(clean_and_check, migrations.RunPython.noop),
        migrations.RemoveConstraint(
            model_name="inventory",
            name="inventory_unique_sku_per_business",
        ),
        AddConstraintIfMissing(
            model_name="inventory",
            constraint=models.UniqueConstraint(
                fields=("business", "sku"), name="inventory_unique_sku_per_business"
            ),
        ),
    ]
