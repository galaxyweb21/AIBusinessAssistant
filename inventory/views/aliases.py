"""Voice nicknames for products: "the blue one", local names, short names."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.get_business import get_business
from accounts.audit import record as audit_record
from inventory.models import Inventory, ProductAlias

MIN_LEN = 2


def validate_alias(business, product, text):
    """Return (clean_text, error). Pure enough to unit test through the view."""
    clean = " ".join(str(text or "").split())
    key = ProductAlias.make_key(clean)
    if len(key) < MIN_LEN:
        return clean, "Type a nickname of at least 2 letters."
    if len(clean) > 60:
        return clean, "Keep the nickname under 60 characters."
    if key == ProductAlias.make_key(product.product_name):
        return clean, "That is already the product's name."
    clash = Inventory.objects.filter(business=business).exclude(pk=product.pk)
    for other in clash.only("product_name"):
        if ProductAlias.make_key(other.product_name) == key:
            return clean, f"\u201c{clean}\u201d is the name of another product ({other.product_name})."
    existing = ProductAlias.objects.filter(business=business, alias_key=key).select_related("product").first()
    if existing:
        return clean, f"\u201c{clean}\u201d is already a nickname for {existing.product.product_name}."
    if ProductAlias.objects.filter(business=business, product=product).count() >= ProductAlias.MAX_PER_PRODUCT:
        return clean, f"A product can have at most {ProductAlias.MAX_PER_PRODUCT} nicknames."
    return clean, None


@login_required
def product_aliases(request):
    business = get_business(request)
    if request.method == "POST":
        product = get_object_or_404(Inventory, pk=request.POST.get("product") or 0, business=business)
        clean, error = validate_alias(business, product, request.POST.get("alias"))
        if error:
            messages.error(request, error)
        else:
            try:
                with transaction.atomic():
                    ProductAlias.objects.create(business=business, product=product, alias=clean)
                    audit_record(request, "Product Nickname Added", f"{request.user.username} added nickname '{clean}' for '{product.product_name}'.", product)
                messages.success(request, f"\u201c{clean}\u201d now means {product.product_name} when you speak.")
            except IntegrityError:
                messages.error(request, "That nickname already exists.")
        return redirect("product_aliases")
    query = (request.GET.get("q") or "").strip()[:80]
    aliases = ProductAlias.objects.filter(business=business).select_related("product").order_by("product__product_name", "alias_key", "id")
    if query:
        aliases = aliases.filter(Q(alias__icontains=query) | Q(product__product_name__icontains=query))
    page_obj = Paginator(aliases, 25).get_page(request.GET.get("page"))
    products = Inventory.objects.filter(business=business).order_by("product_name").only("id", "product_name")
    return render(request, "inventory/product_aliases.html", {
        "aliases": page_obj, "page_obj": page_obj, "q": query, "products": products, "max_per_product": ProductAlias.MAX_PER_PRODUCT,
    })


@login_required
@require_POST
def delete_product_alias(request, pk):
    business = get_business(request)
    alias = get_object_or_404(ProductAlias, pk=pk, business=business)
    text = alias.alias
    audit_record(request, "Product Nickname Removed", f"{request.user.username} removed nickname '{text}' from '{alias.product.product_name}'.", alias.product)
    alias.delete()
    messages.success(request, f"Nickname \u201c{text}\u201d removed.")
    return redirect("product_aliases")
