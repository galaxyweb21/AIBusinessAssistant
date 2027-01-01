"""Taxes and discounts on a sale: one engine for the till, the checkout preview, refunds and edits.

The business chooses how it works on its profile (defaults reproduce the original behaviour):

* ``tax_pricing``   "exclusive" - tax is added on top of the shelf price.  "inclusive" - shelf prices already contain
                    the tax, so it is shown (and reported) but not added again.
* ``tax_base``      "before_discount" - tax is worked out on the full price.  "after_discount" - a discount lowers the
                    amount that is taxed (how most tax rules and most POS systems work).
* ``tax_by_product`` off - every tax applies to every product.  On - a product can be tax-exempt, and a tax can be
                    limited to certain categories.
* ``auto_apply_charges``  every active tax and running discount is added to the sale without the cashier picking.

A discount can be limited to certain categories and to a minimum spend. Taxes and discounts of one kind are added up
(each is worked out on the same amount). Every line (product) gets its own share of the tax and discount, which is what
lets a refund take back exactly the tax that belonged to the refunded items. Each tax and discount is also stored on the
sale as a ``SaleCharge`` line so receipts can list them and later rate changes do not rewrite old sales.
"""
from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace

from sales.models import Discount, SaleCharge, Tax

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
PRICING = ("exclusive", "inclusive")
BASES = ("before_discount", "after_discount")


def cents(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _alloc(value):
    return Decimal(value).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


# ------------------------------------------------------------------ settings and the lists to choose from
def mode(business):
    """(inclusive, after_discount, by_product) for this business."""
    pricing = getattr(business, "tax_pricing", None)
    base = getattr(business, "tax_base", None)
    return (pricing == "inclusive", base == "after_discount", bool(getattr(business, "tax_by_product", False)))


def auto_apply(business):
    return getattr(business, "auto_apply_charges", True) is not False     # unset counts as on


def active_taxes(business):
    return list(Tax.objects.filter(business=business, active=True).prefetch_related("categories").order_by("id"))


def running_discounts(business):
    found = Discount.objects.filter(business=business, active=True).prefetch_related("categories").order_by("id")
    return [d for d in found if d.is_valid()]


def choose(post, business, sale):
    """The taxes and discounts for a new sale: (taxes, discounts).

    * the checkout screen sends the ticked ones (``charges_mode=chips``, ``tax_ids``, ``discount_ids``);
    * a form that names a single tax or discount (older screens, scripts) gets exactly that;
    * otherwise every active tax and running discount, unless the business turned automatic charges off."""
    taxes, discounts = active_taxes(business), running_discounts(business)
    if post.get("charges_mode") == "chips":
        tax_ids, discount_ids = set(post.getlist("tax_ids")), set(post.getlist("discount_ids"))
        return ([t for t in taxes if str(t.id) in tax_ids], [d for d in discounts if str(d.id) in discount_ids])
    if sale is not None and (sale.tax_id or sale.discount_id):
        return ([sale.tax] if sale.tax and sale.tax.active else [], [sale.discount] if sale.discount and sale.discount.is_valid() else [])
    if auto_apply(business):
        return taxes, discounts
    return [], []


def _categories(obj):
    """Category ids a tax or discount is limited to (empty = no limit). Works for saved rows and stand-ins."""
    ids = getattr(obj, "category_ids", None)
    if ids is None:
        ids = {c.id for c in obj.categories.all()} if getattr(obj, "pk", None) else set()
        try:
            obj.category_ids = ids
        except AttributeError:
            pass
    return ids


def stand_in(name, percentage, kind):
    """A tax or discount that is no longer in the lists (a rate an old sale was made with)."""
    pct = Decimal(str(percentage))
    return SimpleNamespace(pk=None, name=name, tax_percentage=pct, percentage=pct, category_ids=set(), min_spend=None, kind=kind)


# ------------------------------------------------------------------ the calculation
def compute(lines, taxes, discounts, business):
    """Work out tax and discount for ``lines`` = [{"total": Decimal, "product": Inventory-like}, ...].

    Returns a namespace: rows (one per tax/discount: kind, name, percentage, amount), tax_total, discount_total,
    grand_total, inclusive, line_tax / line_disc (each line's share, same order as ``lines``)."""
    inclusive, after_discount, by_product = mode(business)
    totals = [Decimal(str(l["total"])) for l in lines]
    products = [l.get("product") for l in lines]
    subtotal = sum(totals, ZERO)
    n = len(lines)

    # ---- discounts
    disc_rows, line_disc = [], [Decimal("0")] * n
    for d in discounts:
        cats = _categories(d)
        elig = [i for i in range(n) if not cats or getattr(products[i], "category_id", None) in cats]
        elig_sub = sum((totals[i] for i in elig), ZERO)
        if not elig or elig_sub <= 0:
            continue
        if d.min_spend and elig_sub < Decimal(str(d.min_spend)):
            continue
        pct = Decimal(str(d.percentage))
        amount = cents(elig_sub * pct / 100)
        disc_rows.append({"kind": "discount", "name": d.name, "percentage": pct, "amount": amount})
        for i in elig:
            line_disc[i] += amount * totals[i] / elig_sub
    discount_total = sum((r["amount"] for r in disc_rows), ZERO)
    if discount_total > subtotal and discount_total > 0:           # discounts never take a sale below zero
        factor = subtotal / discount_total
        for r in disc_rows:
            r["amount"] = cents(r["amount"] * factor)
        line_disc = [x * factor for x in line_disc]
        discount_total = sum((r["amount"] for r in disc_rows), ZERO)

    # ---- taxes
    base = [totals[i] - (line_disc[i] if after_discount else Decimal("0")) for i in range(n)]

    def applies(tax, i):
        if not by_product:
            return True
        product = products[i]
        if product is not None and getattr(product, "tax_exempt", False):
            return False
        cats = _categories(tax)
        return not cats or getattr(product, "category_id", None) in cats

    tax_rows, line_tax = [], [Decimal("0")] * n
    rate = [sum((Decimal(str(t.tax_percentage)) / 100 for t in taxes if applies(t, i)), Decimal("0")) for i in range(n)]
    for t in taxes:
        pct = Decimal(str(t.tax_percentage))
        used = [i for i in range(n) if applies(t, i)]
        if not used:
            continue
        share = ZERO
        for i in used:
            net = base[i] / (1 + rate[i]) if inclusive else base[i]      # inclusive: the price contains every tax
            part = net * pct / 100
            line_tax[i] += part
            share += part
        tax_rows.append({"kind": "tax", "name": t.name or "Tax", "percentage": pct, "amount": cents(share)})
    tax_total = sum((r["amount"] for r in tax_rows), ZERO)

    grand = subtotal - discount_total + (ZERO if inclusive else tax_total)
    return SimpleNamespace(
        rows=tax_rows + disc_rows, tax_total=tax_total, discount_total=discount_total, subtotal=subtotal,
        grand_total=max(ZERO, grand), inclusive=inclusive,
        line_tax=[_alloc(x) for x in line_tax], line_disc=[_alloc(x) for x in line_disc],
    )


# ------------------------------------------------------------------ writing and reading a sale
def _lines_of(sale):
    items = list(sale.items.select_related("product"))
    return items, [{"total": i.price * i.quantity, "product": i.product} for i in items]


def price_sale(sale, taxes, discounts, business, set_links=True):
    """Price a sale from its items (full quantities): stores each line's share and the tax/discount lines, then sets
    the sale's own figures (not saved) for what is still sold. Used for a new sale and when tax/discount is edited."""
    items, lines = _lines_of(sale)
    result = compute(lines, taxes, discounts, business)
    sale.tax_inclusive = result.inclusive
    for item, tax_part, disc_part in zip(items, result.line_tax, result.line_disc):
        item.tax_alloc, item.discount_alloc = tax_part, disc_part
        item.save(update_fields=["tax_alloc", "discount_alloc", "profit"])      # profit is worked out in save()
    SaleCharge.objects.filter(sale=sale).delete()
    SaleCharge.objects.bulk_create([
        SaleCharge(sale=sale, kind=r["kind"], name=r["name"][:60], percentage=r["percentage"], amount=r["amount"],
                   original_amount=r["amount"]) for r in result.rows])
    if set_links:       # the single tax / discount a sale points at (none when several were used)
        sale.tax = taxes[0] if len(taxes) == 1 and getattr(taxes[0], "pk", None) else None
        sale.discount = discounts[0] if len(discounts) == 1 and getattr(discounts[0], "pk", None) else None
    apply_refunds(sale, fresh=True)
    return result


def apply_refunds(sale, fresh=False):
    """Set the sale's subtotal, tax, discount and total for the items still sold (after refunds). Each refunded item
    takes back its own share of the tax and discount; sales made before shares were kept use one even rate.
    ``fresh``: the sale was just priced from scratch, so no share means no tax or discount (not an old sale)."""
    items = list(sale.items.all())
    remaining_subtotal = sum((i.price * i.remaining_quantity for i in items), ZERO)
    inclusive = bool(getattr(sale, "tax_inclusive", False))
    rows = list(sale.charges.all()) if sale.pk else []
    shares = any((i.tax_alloc or 0) or (i.discount_alloc or 0) for i in items)

    if shares:
        def kept(field):
            whole = sum((Decimal(getattr(i, field) or 0) for i in items), Decimal("0"))
            left = sum((Decimal(getattr(i, field) or 0) * i.remaining_quantity / i.quantity for i in items if i.quantity),
                       Decimal("0"))
            return (left / whole) if whole > 0 else Decimal("0")
        tax_kept, disc_kept = kept("tax_alloc"), kept("discount_alloc")
        for r in rows:
            r.amount = cents(r.original_amount * (tax_kept if r.kind == "tax" else disc_kept))
            r.save(update_fields=["amount"])
        remaining_tax = sum((r.amount for r in rows if r.kind == "tax"), ZERO)
        remaining_discount = sum((r.amount for r in rows if r.kind == "discount"), ZERO)
    elif fresh:
        remaining_tax = remaining_discount = ZERO
    else:
        if sale.subtotal and sale.subtotal > 0:
            tax_rate, discount_rate = sale.tax_amount / sale.subtotal, sale.discount_amount / sale.subtotal
        else:
            tax_rate = discount_rate = Decimal("0")
        remaining_tax, remaining_discount = remaining_subtotal * tax_rate, remaining_subtotal * discount_rate
        for r in rows:
            r.amount = cents(remaining_subtotal * r.percentage / 100)
            r.save(update_fields=["amount"])

    sale.subtotal = remaining_subtotal
    sale.tax_amount = remaining_tax
    sale.discount_amount = remaining_discount
    sale.total = max(ZERO, remaining_subtotal - remaining_discount + (ZERO if inclusive else remaining_tax))


def existing(sale, kind):
    """The taxes (or discounts) a sale was made with, as stand-ins, so an edit keeps the rates it was sold with."""
    rows = [c for c in sale.charges.all() if c.kind == kind]
    if rows:
        return [stand_in(c.name, c.percentage, kind) for c in rows]
    amount = sale.tax_amount if kind == "tax" else sale.discount_amount
    if amount and sale.subtotal:
        chosen = sale.tax if kind == "tax" else sale.discount
        name = (chosen.name if chosen else None) or ("Tax" if kind == "tax" else "Discount")
        return [stand_in(name, amount / sale.subtotal * 100, kind)]
    return []
