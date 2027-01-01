"""Daily and weekly sales summary emails.

``enqueue_due`` decides (from the clock) which businesses are owed a summary and queues one job per business per
day; the ``digest`` job builds the email and sends it. The summary covers today (daily) or the last 7 days (weekly)
using the same rules as the Sales Summary report, so the numbers always match the screen.
"""
import datetime
import logging
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.validators import validate_email
from django.db.models import F
from django.template.loader import render_to_string
from django.utils import timezone

from business.models import Business
from dashboard.sales_scope import COUNTED, day_start, day_window
from inventory.models import Inventory
from sales import reports
from sales.models import Sale, SaleItem, TillClosing

from . import jobs
from .models import EmailSummary, StaffProfile

logger = logging.getLogger("jobs")

MAX_EXTRA = 10


def send_time():
    raw = str(getattr(settings, "DIGEST_SEND_TIME", "20:00"))
    try:
        h, m = raw.split(":")
        h, m = int(h), int(m)
        if 0 <= h < 24 and 0 <= m < 60:
            return datetime.time(h, m)
    except ValueError:
        pass
    return datetime.time(20, 0)


def weekly_day():
    try:
        return max(0, min(6, int(getattr(settings, "DIGEST_WEEKLY_DAY", 0))))      # 0 = Monday
    except (TypeError, ValueError):
        return 0


def parse_extra(value):
    """-> (valid addresses, invalid ones). Separators: comma, semicolon, space, new line."""
    good, bad = [], []
    for raw in (value or "").replace(";", ",").replace("\n", ",").replace(" ", ",").split(","):
        raw = raw.strip()
        if not raw:
            continue
        try:
            validate_email(raw)
            if raw.lower() not in [g.lower() for g in good]:
                good.append(raw)
        except ValidationError:
            bad.append(raw)
    return good, bad


def recipients_for(business):
    found = []
    if business.owner_id and business.owner.email:
        found.append(business.owner.email)
    admins = StaffProfile.objects.filter(business=business, role_type="Admin", is_active=True, staff__is_active=True).select_related("staff")
    found += [p.staff.email for p in admins if p.staff and p.staff.email]
    summary = EmailSummary.objects.filter(business=business).first()
    if summary:
        found += parse_extra(summary.extra_recipients)[0][:MAX_EXTRA]
    out = []
    for address in found:
        try:
            validate_email(address)
        except ValidationError:
            continue
        if address.lower() not in [o.lower() for o in out]:
            out.append(address)
    return out


def due(now=None):
    """[(business, frequency, local date)] owed a summary right now (not yet queued is checked by the unique key)."""
    now = timezone.localtime(now or timezone.now())
    if now.time() < send_time():
        return []
    result = []
    for s in EmailSummary.objects.exclude(frequency="off").select_related("business"):
        if s.frequency == "weekly" and now.weekday() != weekly_day():
            continue
        result.append((s.business, s.frequency, now.date()))
    return result


def job_key(business, frequency, day):
    return f"digest:{business.pk}:{frequency}:{day.isoformat()}"


def enqueue_due(now=None):
    made = 0
    for business, frequency, day in due(now):
        _, created = jobs.enqueue(job_key(business, frequency, day), "digest", business, {"frequency": frequency, "day": day.isoformat()})
        made += created
    return made


def build(business, frequency, day):
    first = day if frequency == "daily" else day - datetime.timedelta(days=6)
    data = reports.build(business, first, day)
    top = {}
    for item in SaleItem.objects.filter(sale__business=business, sale__status__in=COUNTED, **{f"sale__{k}": v for k, v in day_window(first, day).items()}).select_related("product"):
        qty = item.remaining_quantity
        if qty:
            row = top.setdefault(item.product.product_name, [0, Decimal("0.00")])
            row[0] += qty
            row[1] += item.remaining_total
    data["top_products"] = [{"name": n, "units": u, "revenue": r} for n, (u, r) in sorted(top.items(), key=lambda kv: -kv[1][1])[:5]]
    data["low_stock"] = Inventory.objects.filter(business=business, track_stock=True).filter(stock_quantity__lte=F("minimum_stock")).count()
    data["out_of_stock"] = Inventory.objects.filter(business=business, track_stock=True, stock_quantity=0).count()
    closing = TillClosing.objects.filter(business=business, period_end__gte=day_start(day)).order_by("-period_end").first()
    data["closing"] = closing
    data["frequency"] = frequency
    data["business"] = business
    data["pending_sales"] = Sale.objects.filter(business=business, status="Proforma", **day_window(first, day)).count()
    return data


def render(business, frequency, day):
    from AIBusinessAssistant.uilang import direction, translate_text, valid_language
    lang = valid_language(getattr(business, "document_language", "")) or "en"
    data = build(business, frequency, day)
    label = "Daily" if frequency == "daily" else "Weekly"
    when = data["first"].strftime("%d %b %Y") if frequency == "daily" else f"{data['first']:%d %b} - {data['last']:%d %b %Y}"
    title = translate_text(f"{label} sales summary", lang)
    subject = f"{title} - {business.name} - {when}"
    ctx = {**data, "label": label, "when": when, "doc_lang": lang, "doc_dir": direction(lang)}
    return subject, render_to_string("emails/sales_summary.txt", ctx), render_to_string("emails/sales_summary.html", ctx)


def send(business, frequency, day, recipients):
    subject, text, html = render(business, frequency, day)
    message = EmailMultiAlternatives(subject.replace("\n", " "), text, settings.DEFAULT_FROM_EMAIL, recipients)
    message.attach_alternative(html, "text/html")
    message.send(fail_silently=False)


@jobs.handler("digest")
def run_digest(job):
    business = job.business
    summary = EmailSummary.objects.filter(business=business).first() if business else None
    if business is None or summary is None or summary.frequency == "off":
        raise jobs.JobSkipped("Summaries are switched off")
    recipients = recipients_for(business)
    if not recipients:
        raise jobs.JobSkipped("No email address to send to")
    day = datetime.date.fromisoformat(job.payload["day"])
    send(business, job.payload.get("frequency", "daily"), day, recipients)
    summary.last_sent_at = timezone.now()
    summary.save(update_fields=["last_sent_at"])
    return f"Sent to {len(recipients)} address{'es' if len(recipients) != 1 else ''}"
