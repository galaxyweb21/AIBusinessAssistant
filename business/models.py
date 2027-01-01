import os
from datetime import datetime

from django.db import models
from django.contrib.auth.models import User


def get_file_path(request, filename):

    original_filename = filename

    nowTime = datetime.now().strftime('%y%m%d%H%M%S')

    filename = f"{nowTime}_{original_filename}"

    return os.path.join('uploads/', filename)


class Business(models.Model):
    owner = models.OneToOneField(User, on_delete=models.CASCADE)
    name = models.CharField(max_length=255)
    business_type = models.CharField(max_length=100, blank=True, null=True)
    description = models.TextField(blank=True, null=True)
    logo = models.ImageField(upload_to='business/', blank=True, null=True, default='business/No-Picture.png')
    created_at = models.DateTimeField(auto_now_add=True)
    # Language of receipts, invoices and e-mailed summaries (screens follow each person's own choice).
    document_language = models.CharField(max_length=3, default='en', blank=True, null=True)
    # When on, every active tax and every running discount is added to each sale automatically.
    auto_apply_charges = models.BooleanField(default=True, null=True)
    # How tax works for this business (the admin chooses on the business profile):
    #   tax_pricing    "exclusive": tax is added on top of the shelf price; "inclusive": shelf prices already contain it
    #   tax_base       "before_discount": tax on the full price; "after_discount": a discount lowers the taxable amount
    #   tax_by_product  off: every tax applies to everything; on: products can be exempt and a tax can be limited to categories
    tax_pricing = models.CharField(max_length=10, default='exclusive', blank=True, null=True)
    tax_base = models.CharField(max_length=20, default='before_discount', blank=True, null=True)
    tax_by_product = models.BooleanField(default=False, null=True)

    def __str__(self):
        return self.name