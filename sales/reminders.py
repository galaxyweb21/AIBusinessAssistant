"""Reminders to customers who owe money: the wording, an email, and ready-made SMS / WhatsApp links.

No SMS gateway is needed: the links open the phone's own messaging app with the text filled in, so the person at the
till presses send. Email goes through the server's normal mail settings.
"""
import re
from datetime import timedelta
from urllib.parse import quote

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.mail import send_mail
from django.utils import timezone

from accounts.models import AuditLog

ACTION = "Debtor Reminder"
COOLDOWN_HOURS = 24
AUTO_REPEAT_DAYS = 6          # an automatic reminder skips anyone reminded (by anyone) in the last 6 days


def text(customer, owed, business):
    return (f"Hello {customer.full_name}, this is a friendly reminder from {business.name}: "
            f"you have an outstanding balance of {owed:.2f}. Please settle it at your earliest convenience. Thank you.")


def phone_digits(phone):
    """International digits for a phone number, or "" when it is not usable. A local number starting with 0 gets the
    country code from DEFAULT_PHONE_COUNTRY_CODE (233 = Ghana)."""
    raw = (phone or "").strip()
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return ""
    if raw.startswith("+"):
        pass
    elif raw.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = str(getattr(settings, "DEFAULT_PHONE_COUNTRY_CODE", "233")) + digits[1:]
    return digits if 8 <= len(digits) <= 15 else ""


def sms_link(customer, owed, business):
    digits = phone_digits(customer.phone)
    return f"sms:+{digits}?body={quote(text(customer, owed, business))}" if digits else ""


def whatsapp_link(customer, owed, business):
    digits = phone_digits(customer.phone)
    return f"https://wa.me/{digits}?text={quote(text(customer, owed, business))}" if digits else ""


def last_reminded(customer):
    return (AuditLog.objects.filter(action=ACTION, content_type=ContentType.objects.get_for_model(type(customer)),
                                    object_id=customer.pk).values_list("created_at", flat=True).first())


def recently_reminded(customer):
    when = last_reminded(customer)
    return bool(when and timezone.now() - when < timedelta(hours=COOLDOWN_HOURS))


def send_email(customer, owed, business):
    """True when the mail was handed to the mail server."""
    if not customer.email:
        return False
    send_mail(f"Payment reminder from {business.name}", text(customer, owed, business),
              getattr(settings, "DEFAULT_FROM_EMAIL", None), [customer.email], fail_silently=False)
    return True


def log(user, description, customer, ip=None):
    AuditLog.objects.create(user=user, action=ACTION, description=description,
                            content_type=ContentType.objects.get_for_model(type(customer)), object_id=customer.pk, ip_address=ip)


# ---- automatic reminders ---------------------------------------------------------
def remind_time():
    import datetime
    raw = str(getattr(settings, "DEBTOR_REMIND_TIME", "09:00"))
    try:
        h, m = (int(x) for x in raw.split(":"))
        if 0 <= h < 24 and 0 <= m < 60:
            return datetime.time(h, m)
    except ValueError:
        pass
    return datetime.time(9, 0)


def due(now=None):
    """[(business, local date)] whose automatic reminders are owed right now."""
    from .models import DebtorReminderSetting
    now = timezone.localtime(now or timezone.now())
    if now.time() < remind_time():
        return []
    return [(s.business, now.date()) for s in DebtorReminderSetting.objects.filter(enabled=True, weekday=now.weekday())
            .select_related("business")]


def enqueue_due(now=None):
    from accounts import jobs
    made = 0
    for business, day in due(now):
        _, created = jobs.enqueue(f"debtor-reminders:{business.pk}:{day.isoformat()}", "debtor_reminders", business,
                                  {"day": day.isoformat()})
        made += created
    return made


def run_for(business, setting, now=None):
    """Emails every eligible debtor. Returns a one-line result."""
    from . import debt
    now = now or timezone.now()
    sent = skipped_recent = no_email = failed = young = 0
    for row in debt.debtors(business):
        customer = row["customer"]
        if row["since"] and (now - row["since"]).days < setting.min_days_owed:
            young += 1
            continue
        if not customer.email:
            no_email += 1
            continue
        when = last_reminded(customer)
        if when and now - when < timedelta(days=AUTO_REPEAT_DAYS):
            skipped_recent += 1
            continue
        try:
            send_email(customer, row["owed"], business)
        except Exception:  # noqa: BLE001 - one bad address must not stop the others
            failed += 1
            continue
        log(None, f"Automatic payment reminder ({row['owed']}) emailed to {customer.full_name}.", customer)
        sent += 1
    return (f"{sent} emailed; skipped: {young} owed less than {setting.min_days_owed} days, {skipped_recent} reminded recently, "
            f"{no_email} with no email, {failed} failed")[:200]


def _register():
    from accounts import jobs

    @jobs.handler("debtor_reminders")
    def run_debtor_reminders(job):
        from .models import DebtorReminderSetting
        business = job.business
        setting = DebtorReminderSetting.objects.filter(business=business).first() if business else None
        if setting is None or not setting.enabled:
            raise jobs.JobSkipped("Automatic reminders are switched off")
        result = run_for(business, setting)
        setting.last_run_at = timezone.now()
        setting.last_result = result
        setting.save(update_fields=["last_run_at", "last_result"])
        return result


_register()
