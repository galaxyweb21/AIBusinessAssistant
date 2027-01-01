"""Customer credit: who owes what, taking a payment from a customer, their statement and a payment receipt."""
import csv
import logging
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.csv_utils import safe_cell
from accounts.get_business import get_business
from accounts.models import AuditLog

from .. import debt, reminders
from ..models import Customer, CustomerPayment, DebtorReminderSetting, Sale
from .common import _get_client_ip

MAX_BULK = 200
METHODS = [m for m, _ in Sale.PAYMENT_METHODS]


def _money(raw):
    try:
        value = Decimal(str(raw or "").replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return value.quantize(Decimal("0.01")) if value.is_finite() else None


def _log(request, action, text, obj):
    AuditLog.objects.create(user=request.user, action=action, description=text,
                            content_type=ContentType.objects.get_for_model(type(obj)), object_id=obj.pk,
                            ip_address=_get_client_ip(request))


@login_required
def debtors(request):
    business = get_business(request)
    search = (request.GET.get("search") or "").strip()
    rows = debt.debtors(business, search)
    now = timezone.now()
    for r in rows:
        r["days"] = (now - r["since"]).days if r["since"] else 0
        c = r["customer"]
        r["sms"] = reminders.sms_link(c, r["owed"], business)
        r["whatsapp"] = reminders.whatsapp_link(c, r["owed"], business)
        r["last_reminder"] = reminders.last_reminded(c)
    setting = DebtorReminderSetting.objects.filter(business=business).first()
    return render(request, "sales/debtors.html", {
        "auto": setting or DebtorReminderSetting(business=business), "weekdays": DebtorReminderSetting.WEEKDAYS,
        "business": business, "title": "Debtors", "rows": rows, "search": search,
        "total_owed": sum((r["owed"] for r in rows), Decimal("0.00")),
        "over_30": sum((r["owed"] for r in rows if r["days"] > 30), Decimal("0.00")),
    })


@login_required
def debtors_csv(request):
    business = get_business(request)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="debtors-{timezone.localdate()}.csv"'
    w = csv.writer(response)
    w.writerow(["Customer", "Phone", "Owes", "Unpaid sales", "Oldest unpaid sale", "Last payment", "Credit limit"])
    for r in debt.debtors(business, (request.GET.get("search") or "").strip()):
        c = r["customer"]
        w.writerow([safe_cell(c.full_name), safe_cell(c.phone or ""), r["owed"], r["open_sales"],
                    timezone.localtime(r["since"]).date() if r["since"] else "",
                    timezone.localtime(r["last_payment"]).date() if r["last_payment"] else "", c.credit_limit or ""])
    return response


@login_required
def customer_statement(request, pk):
    business = get_business(request)
    customer = get_object_or_404(Customer, pk=pk, business=business)
    entries = debt.statement(customer)
    return render(request, "sales/customer_statement.html", {
        "business": business, "title": f"{customer.full_name} · Statement", "customer": customer, "entries": entries,
        "balance": debt.balance(customer), "methods": METHODS,
        "sms": reminders.sms_link(customer, debt.balance(customer), business),
        "whatsapp": reminders.whatsapp_link(customer, debt.balance(customer), business),
        "last_reminder": reminders.last_reminded(customer),
    })


@login_required
@require_POST
def payment_create(request, pk):
    business = get_business(request)
    customer = get_object_or_404(Customer, pk=pk, business=business)
    amount = _money(request.POST.get("amount"))
    method = request.POST.get("payment_method")
    owed = debt.balance(customer)
    back = redirect("customer_statement", pk=customer.pk)
    if amount is None or amount <= 0:
        messages.error(request, "The amount must be more than zero.")
        return back
    if method not in METHODS:
        messages.error(request, "Choose how the customer paid.")
        return back
    if amount > owed:
        messages.error(request, f"{customer.full_name} owes {owed:.2f}. The payment cannot be more than that.")
        return back
    payment = CustomerPayment.objects.create(
        business=business, customer=customer, amount=amount, payment_method=method, received_by=request.user,
        reference=(request.POST.get("reference") or "").strip()[:80], note=(request.POST.get("note") or "").strip()[:255])
    _log(request, "Customer Payment", f"{request.user.username} received {amount} ({method}) from {customer.full_name}; "
                                      f"they now owe {owed - amount}.", payment)
    messages.success(request, f"Payment {payment.number} of {amount:.2f} recorded.")
    request.session["debt_receipt"] = payment.pk
    return back


@login_required
def payment_receipt(request, pk):
    business = get_business(request)
    payment = get_object_or_404(CustomerPayment.objects.select_related("customer", "received_by"), pk=pk, business=business)
    return render(request, "sales/payment_receipt.html", {
        "business": business, "payment": payment, "customer": payment.customer, "balance": debt.balance(payment.customer),
        "title": payment.number})


@login_required
@require_POST
def payment_delete(request, pk):
    business = get_business(request)
    payment = get_object_or_404(CustomerPayment, pk=pk, business=business)
    customer = payment.customer
    _log(request, "Customer Payment Deleted", f"{request.user.username} deleted payment {payment.number} of {payment.amount} "
                                              f"({payment.payment_method}) from {customer.full_name}.", payment)
    payment.delete()
    messages.success(request, "Payment deleted. The amount is owed again.")
    return redirect("customer_statement", pk=customer.pk)


@login_required
@require_POST
def customer_credit_limit(request, pk):
    business = get_business(request)
    customer = get_object_or_404(Customer, pk=pk, business=business)
    raw = (request.POST.get("credit_limit") or "").strip()
    if raw == "":
        customer.credit_limit = None
    else:
        limit = _money(raw)
        if limit is None or limit < 0:
            messages.error(request, "Enter a credit limit of zero or more, or leave it empty for no limit.")
            return redirect("customer_statement", pk=customer.pk)
        customer.credit_limit = limit
    customer.save(update_fields=["credit_limit"])
    _log(request, "Credit Limit", f"{request.user.username} set {customer.full_name}'s credit limit to "
                                  f"{customer.credit_limit if customer.credit_limit is not None else 'no limit'}.", customer)
    messages.success(request, "Credit limit saved.")
    return redirect("customer_statement", pk=customer.pk)


def _remind(request, business, customer, owed):
    """-> "sent" | "recent" | "no_email" | "failed"."""
    if not customer.email:
        return "no_email"
    if reminders.recently_reminded(customer):
        return "recent"
    try:
        reminders.send_email(customer, owed, business)
    except Exception:  # noqa: BLE001 - a mail server problem must never break the page
        logging.getLogger(__name__).exception("Debtor reminder could not be sent")
        return "failed"
    reminders.log(request.user, f"{request.user.username} emailed a payment reminder ({owed}) to {customer.full_name}.", customer,
                  _get_client_ip(request))
    return "sent"


@login_required
@require_POST
def debtor_remind(request, pk):
    """Emails one customer a reminder of what they owe (at most one a day each)."""
    business = get_business(request)
    customer = get_object_or_404(Customer, pk=pk, business=business)
    owed = debt.balance(customer)
    if owed <= 0:
        messages.info(request, f"{customer.full_name} does not owe anything.")
    else:
        result = _remind(request, business, customer, owed)
        messages.add_message(request, messages.SUCCESS if result == "sent" else messages.WARNING, {
            "sent": f"Reminder emailed to {customer.full_name}.",
            "recent": f"{customer.full_name} was already reminded in the last 24 hours.",
            "no_email": f"{customer.full_name} has no email address. Use the SMS or WhatsApp button instead.",
            "failed": "The reminder could not be sent. Check the email settings and try again.",
        }[result])
    if request.POST.get("next") == "statement":
        return redirect("customer_statement", pk=customer.pk)
    return redirect("debtors")


@login_required
@require_POST
def debtors_remind_all(request):
    """Emails every debtor who has an email address and has not been reminded in the last 24 hours."""
    business = get_business(request)
    counts = {"sent": 0, "recent": 0, "no_email": 0, "failed": 0}
    for row in debt.debtors(business)[:MAX_BULK]:
        counts[_remind(request, business, row["customer"], row["owed"])] += 1
    messages.success(request, f"{counts['sent']} reminder(s) emailed.")
    skipped = counts["recent"] + counts["no_email"] + counts["failed"]
    if skipped:
        messages.warning(request, f"{skipped} skipped: {counts['recent']} reminded in the last 24 hours, "
                                  f"{counts['no_email']} with no email address, {counts['failed']} that could not be sent.")
    return redirect("debtors")


@login_required
@require_POST
def debtor_reminder_settings(request):
    """Switch automatic weekly reminders on or off and choose the day and how long a debt must be old."""
    business = get_business(request)
    try:
        weekday = int(request.POST.get("weekday", 0))
        days = int(request.POST.get("min_days_owed", 7))
    except ValueError:
        weekday, days = -1, -1
    if not 0 <= weekday <= 6 or not 0 <= days <= 365:
        messages.error(request, "Choose a day of the week and a number of days between 0 and 365.")
        return redirect("debtors")
    setting, _ = DebtorReminderSetting.objects.get_or_create(business=business)
    setting.enabled = request.POST.get("enabled") == "on"
    setting.weekday, setting.min_days_owed = weekday, days
    setting.save(update_fields=["enabled", "weekday", "min_days_owed"])
    AuditLog.objects.create(user=request.user, action="Debtor Reminder Settings",
                            description=f"{request.user.username} set automatic reminders to "
                                        f"{'on (' + dict(DebtorReminderSetting.WEEKDAYS)[weekday] + ', owed ' + str(days) + '+ days)' if setting.enabled else 'off'}.",
                            content_type=ContentType.objects.get_for_model(DebtorReminderSetting), object_id=setting.pk,
                            ip_address=_get_client_ip(request))
    messages.success(request, "Automatic reminder settings saved.")
    return redirect("debtors")
