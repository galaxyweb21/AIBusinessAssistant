from decimal import Decimal

from django.contrib.auth.models import User

from accounts.models import StaffProfile
from business.models import Business
from inventory.models import Inventory
from sales.models import Customer

PASSWORD = "S3cure-Pass-for-tests!"


def make_tenant(slug, role="Admin"):
    """Create an owner user, their Business and an Admin StaffProfile."""
    user = User.objects.create_user(username=f"{slug}-owner", password=PASSWORD, email=f"{slug}@example.com")
    business = Business.objects.create(owner=user, name=f"{slug.title()} Ltd")
    StaffProfile.objects.create(staff=user, business=business, role_type=role)
    return user, business


def make_product(business, name="Widget", stock=10, cost="5.00", price="9.00"):
    return Inventory.objects.create(
        business=business,
        product_name=name,
        stock_quantity=stock,
        cost_price=Decimal(cost),
        selling_price=Decimal(price),
    )


def make_customer(business, name="Ama"):
    return Customer.objects.create(business=business, full_name=name)
