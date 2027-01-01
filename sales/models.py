from django.db import IntegrityError, models, transaction
from business.models import Business
from inventory.models import Inventory
from datetime import date, datetime, timedelta
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils.crypto import get_random_string
import secrets
from django.utils import timezone

from django.utils.timezone import now
from django.db.models import Max
import re
from django.contrib.auth.models import User


class Tax(models.Model):
    name = models.CharField(max_length=50, null=True)
    tax_percentage = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    business = models.ForeignKey('business.Business', on_delete=models.CASCADE, null=True)
    active = models.BooleanField(default=True)
    # Optional: only these categories are taxed (empty = every product). Used when "tax by product" is on.
    categories = models.ManyToManyField('catalog.Category', blank=True, related_name='+')

    def get_rate(self):
        return self.tax_percentage / 100

    def __str__(self):
        return f"{self.name} ({self.tax_percentage}%)"


class Discount(models.Model):
    business = models.ForeignKey(
        Business,
        on_delete=models.CASCADE,
        related_name='discounts'
    )

    name = models.CharField(max_length=50)

    percentage = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    start_date = models.DateField(
        blank=True,
        null=True
    )

    end_date = models.DateField(
        blank=True,
        null=True
    )

    active = models.BooleanField(default=True)
    # Optional rules: only these categories get the discount (empty = everything) and only above a minimum spend.
    categories = models.ManyToManyField('catalog.Category', blank=True, related_name='+')
    min_spend = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    class Meta:
        ordering = ['name']

    def is_valid(self):
        from django.utils import timezone

        today = timezone.localdate()

        return (
            self.active and
            (self.start_date is None or self.start_date <= today) and
            (self.end_date is None or self.end_date >= today)
        )

    def __str__(self):
        return f"{self.name} ({self.percentage}%)"


class SaleCharge(models.Model):
    """One tax or discount that was applied to a sale, kept as it was on the day (name, rate and amount), so a receipt
    can list "VAT 12.5%" and "NHIL 2.5%" separately even if the rates change later."""
    KINDS = (("tax", "Tax"), ("discount", "Discount"))

    sale = models.ForeignKey("Sale", on_delete=models.CASCADE, related_name="charges")
    kind = models.CharField(max_length=10, choices=KINDS)
    name = models.CharField(max_length=60)
    percentage = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    # What this line came to for the whole sale before any refund (``amount`` follows the items still sold).
    original_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    class Meta:
        ordering = ["kind", "id"]

    def __str__(self):
        return f"{self.name} ({self.percentage}%) {self.amount}"


class ExpenseCategory(models.Model):
    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="expense_categories")
    name = models.CharField(max_length=60)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["business", "name"], name="uniq_expense_category_per_business")]

    def __str__(self):
        return self.name


class Expense(models.Model):
    """Money the business spent that is not stock (rent, wages, transport...). Counted against profit."""
    PAYMENT_METHODS = (("Cash", "Cash"), ("Mobile Money", "Mobile Money"), ("Card", "Card"), ("Bank Transfer", "Bank Transfer"))

    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="expenses")
    category = models.ForeignKey(ExpenseCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name="expenses")
    description = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    date = models.DateField(default=timezone.localdate)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHODS, default="Cash")
    # Cash taken out of the till drawer to pay it: the till should then hold that much less when it is closed.
    from_till = models.BooleanField(default=False)
    reference = models.CharField(max_length=80, blank=True)
    note = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["business", "date"], name="expense_biz_date_idx")]

    def __str__(self):
        return f"{self.description} ({self.amount})"


class Customer(models.Model):

    business = models.ForeignKey(Business, on_delete=models.CASCADE)
    full_name = models.CharField(max_length=255)
    phone = models.CharField(max_length=20, blank=True, null=True)
    email = models.EmailField(blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    # The most this customer may owe at once. Empty = no limit (what every customer had before).
    credit_limit = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    def __str__(self):
        return self.full_name


class CustomerPayment(models.Model):
    """Money a customer paid later towards what they owe (sales that were not paid in full at the till)."""
    business = models.ForeignKey(Business, on_delete=models.CASCADE)
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="payments")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    payment_method = models.CharField(max_length=50, default="Cash")
    reference = models.CharField(max_length=80, blank=True, default="")
    note = models.CharField(max_length=255, blank=True, default="")
    received_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["business", "created_at"], name="custpay_biz_created_idx"),
                   models.Index(fields=["customer", "created_at"], name="custpay_cust_created_idx")]

    @property
    def number(self):
        return f"PAY-{self.pk:06d}"


class DebtorReminderSetting(models.Model):
    """Per-business choice of automatic payment reminder emails to customers who owe money."""
    WEEKDAYS = ((0, "Monday"), (1, "Tuesday"), (2, "Wednesday"), (3, "Thursday"), (4, "Friday"), (5, "Saturday"), (6, "Sunday"))

    business = models.OneToOneField(Business, on_delete=models.CASCADE, related_name="debtor_reminders")
    enabled = models.BooleanField(default=False)
    weekday = models.PositiveSmallIntegerField(default=0, choices=WEEKDAYS)
    min_days_owed = models.PositiveSmallIntegerField(default=7)     # only customers whose oldest unpaid sale is at least this old
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_result = models.CharField(max_length=200, blank=True, default="")


class Sale(models.Model):

    PAYMENT_METHODS = (
        ('Cash', 'Cash'),
        ('Mobile Money', 'Mobile Money'),
        ('Card', 'Card'),
        ('Bank Transfer', 'Bank Transfer'),
    )

    SALE_STATUS = (
        ('Completed', 'Completed'),
        ('Proforma', 'Pro-forma'),
        ('Partially Refunded', 'Partially Refunded'),
        ('Refunded', 'Refunded'),
    )

    business = models.ForeignKey(Business, on_delete=models.CASCADE)
    customer = models.ForeignKey(Customer, on_delete=models.SET_NULL, null=True, blank=True)
    tax = models.ForeignKey(Tax, on_delete=models.SET_NULL, null=True, blank=True)
    discount = models.ForeignKey(Discount, on_delete=models.SET_NULL, null=True, blank=True)
    invoice_number = models.CharField(max_length=30, unique=True, blank=True, null=True)
    receipt_number = models.CharField(max_length=30, unique=True, blank=True, null=True)
    # One-time key from the checkout form: a replayed POST (back button, network retry) cannot create a second sale.
    idempotency_key = models.CharField(max_length=64, unique=True, blank=True, null=True, editable=False)
    payment_method = models.CharField(max_length=50, choices=PAYMENT_METHODS, blank=True, null=True)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    # NEW — actually persisted now instead of being lost on save()
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    amount_paid = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    change = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    # True when the shelf prices already contained the tax (the tax is shown, not added). Set when the sale is made.
    tax_inclusive = models.BooleanField(default=False, null=True)
    staff = models.ForeignKey(User, on_delete=models.DO_NOTHING, null=True, blank=True)
    status = models.CharField(max_length=20, choices=SALE_STATUS, default='Completed')
    refund_date = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["business", "created_at"], name="sale_biz_created_idx"),
            models.Index(fields=["business", "status", "created_at"], name="sale_biz_status_created_idx"),
        ]

    # =========================
    # BUSINESS CODE HELPER
    # =========================
    def get_business_code(self):
        name = self.business.name if self.business else "BUSINESS"
        words = re.findall(r'[A-Za-z]+', name.upper())

        if not words:
            return "BIZ"

        if len(words) == 1:
            return words[0][:3]

        return "".join(w[0] for w in words[:3])[:3]

    # =========================
    # SAVE
    # =========================
    def save(self, *args, **kwargs):

        generated_invoice = not self.invoice_number
        if generated_invoice:
            self.invoice_number = self._next_invoice_number()

        if not self.receipt_number:
            # Second-resolution timestamp + short random suffix: receipt numbers are
            # globally unique, so two sales in the same second must not collide.
            timestamp = now().strftime("%Y%m%d%H%M%S")
            for _ in range(10):
                candidate = f"RCPT-{timestamp}-{get_random_string(4, '0123456789ABCDEFGHJKLMNPQRSTUVWXYZ')}"
                if not Sale.objects.filter(receipt_number=candidate).exists():
                    break
            self.receipt_number = candidate

        if not generated_invoice:
            return super().save(*args, **kwargs)
        # Invoice numbers are unique across ALL businesses, so another business (same initials) or a
        # simultaneous sale can take the number first: pick the next free one and try again.
        for attempt in range(5):
            try:
                with transaction.atomic():
                    return super().save(*args, **kwargs)
            except IntegrityError as exc:
                if "invoice_number" not in str(exc) or attempt == 4:
                    raise
                self.invoice_number = self._next_invoice_number(skip=self.invoice_number)

    def _next_invoice_number(self, skip=None):
        prefix = f"INV-{self.get_business_code()}-{now().strftime('%Y%m%d')}-"
        last = (Sale.objects.filter(invoice_number__startswith=prefix).order_by("-id")
                .values_list("invoice_number", flat=True).first())
        try:
            seq = int(last.split("-")[-1]) + 1 if last else 1
        except ValueError:
            seq = 1
        while True:
            candidate = f"{prefix}{seq:04d}"
            if candidate != skip and not Sale.objects.filter(invoice_number=candidate).exists():
                return candidate
            seq += 1

    # =========================
    # PROPERTIES
    # =========================
    @property
    def total_items(self):
        return sum(
            i.remaining_quantity
            for i in self.items.all()
        )

    @property
    def total_profit(self):
        return sum((item.remaining_profit for item in self.items.all() if item.remaining_quantity > 0), 0)

    @property
    def can_refund(self):
        if self.status not in ('Completed', 'Partially Refunded'):
            return False      # pro-forma invoices never took stock or money, so there is nothing to refund

        refund_window = now() - timedelta(hours=24)
        return self.created_at >= refund_window

    def __str__(self):
        return str(self.receipt_number)


def _sale_charges(self, kind):
    return [c for c in self.charges.all() if c.kind == kind]


Sale.tax_charges = property(lambda self: _sale_charges(self, "tax"))
Sale.discount_charges = property(lambda self: _sale_charges(self, "discount"))


class SaleItem(models.Model):

    sale = models.ForeignKey(
        Sale,
        on_delete=models.CASCADE,
        related_name='items'
    )
    # This line's share of the sale's tax and discount for the whole quantity sold (refunds take back their part).
    tax_alloc = models.DecimalField(max_digits=14, decimal_places=4, default=0, null=True)
    discount_alloc = models.DecimalField(max_digits=14, decimal_places=4, default=0, null=True)

    product = models.ForeignKey(
        Inventory,
        on_delete=models.CASCADE
    )

    quantity = models.PositiveIntegerField(
        default=1
    )

    price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    cost_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    total = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    profit = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    refunded_quantity = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(
        auto_now_add=True,
        null=True,
        blank=True
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        null=True,
        blank=True
    )

    class Meta:

        ordering = ['-id']

        verbose_name = 'Sale Item'

        verbose_name_plural = 'Sale Items'

    def save(self, *args, **kwargs):

        # =========================
        # AUTO CALCULATE TOTAL
        # =========================
        self.total = (
            self.price *
            self.quantity
        )

        # =========================
        # AUTO CALCULATE PROFIT
        # =========================
        self.profit = (
            (
                self.price -
                self.included_tax_per_unit -
                self.cost_price
            ) * self.quantity
        )

        super().save(*args, **kwargs)

    def __str__(self):

        return (
            f"{self.product.product_name}"
            f" x {self.quantity}"
        )

    @property
    def remaining_quantity(self):
        return max(
            0,
            self.quantity - self.refunded_quantity
        )

    @property
    def remaining_total(self):
        return (
                self.remaining_quantity *
                self.price
        )

    @property
    def included_tax_per_unit(self):
        """Tax that is part of the shelf price (tax-inclusive sales only): it is not the shop's profit."""
        if self.sale_id and self.quantity and self.tax_alloc and getattr(self.sale, "tax_inclusive", False):
            return self.tax_alloc / self.quantity
        return 0

    @property
    def remaining_profit(self):
        return (
                (self.price - self.included_tax_per_unit - self.cost_price)
                * self.remaining_quantity
        )

    @property
    def is_fully_refunded(self):
        return self.remaining_quantity <= 0

    @property
    def can_refund(self):
        return self.remaining_quantity > 0


class SalesMetric(models.Model):
    business = models.ForeignKey(Business, on_delete=models.CASCADE)
    date = models.DateField(default=timezone.now)

    daily_sales = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    weekly_sales = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    monthly_sales = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    total_revenue = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_profit = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    class Meta:
        unique_together = ('business', 'date')


class Refund(models.Model):
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE)
    business = models.ForeignKey(Business, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)
    reason = models.TextField(blank=True, null=True)
    processed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)

    class Meta:
        indexes = [models.Index(fields=["business", "created_at"], name="refund_biz_created_idx")]


class RefundItem(models.Model):
    refund = models.ForeignKey(Refund, related_name='items', on_delete=models.CASCADE)
    sale_item = models.ForeignKey(SaleItem, on_delete=models.CASCADE)

    quantity = models.PositiveIntegerField()

    unit_price = models.DecimalField(max_digits=12, decimal_places=2)





class TillClosing(models.Model):
    """End-of-day close: what each payment method should hold since the last close, against what was counted.

    Rows are a record: they are never edited. A new close starts where the previous one ended.
    """

    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="till_closings")
    reference = models.CharField(max_length=30)
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    closed_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, related_name="+")
    closed_at = models.DateTimeField(auto_now_add=True)
    notes = models.CharField(max_length=300, blank=True)
    total_expected = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_counted = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_difference = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        ordering = ["-period_end", "-id"]
        constraints = [models.UniqueConstraint(fields=["business", "reference"], name="uniq_tillclosing_ref_per_business")]

    def __str__(self):
        return self.reference


class TillClosingLine(models.Model):
    closing = models.ForeignKey(TillClosing, on_delete=models.CASCADE, related_name="lines")
    method = models.CharField(max_length=50)
    sales_count = models.PositiveIntegerField(default=0)
    expected = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    counted = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    difference = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        ordering = ["id"]
