"""Email summaries page: choose daily / weekly / off, add addresses, send a test, see recent jobs, retry a failed one."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts import digest, jobs
from accounts.audit import record as audit_record
from accounts.get_business import get_business
from accounts.models import BackgroundJob, EmailSummary


@login_required
def email_summaries(request):
    business = get_business(request)
    summary, _ = EmailSummary.objects.get_or_create(business=business)
    if request.method == "POST":
        frequency = request.POST.get("frequency", "off")
        if frequency not in dict(EmailSummary.FREQUENCIES):
            frequency = "off"
        good, bad = digest.parse_extra(request.POST.get("extra_recipients", ""))
        if bad:
            messages.error(request, "These do not look like email addresses: " + ", ".join(bad[:5]) + ". Nothing was saved.")
        elif len(good) > digest.MAX_EXTRA:
            messages.error(request, f"At most {digest.MAX_EXTRA} extra addresses. Nothing was saved.")
        else:
            old = f"{summary.frequency}, {summary.extra_recipients or 'no extra addresses'}"
            summary.frequency = frequency
            summary.extra_recipients = ", ".join(good)
            summary.save()
            audit_record(request, "Email Summary Settings",
                         f"{request.user.username} changed email summaries: {old} -> {summary.frequency}, {summary.extra_recipients or 'no extra addresses'}", summary)
            messages.success(request, "Email summary settings saved.")
        return redirect("email_summaries")
    recent = BackgroundJob.objects.filter(business=business).order_by("-created_at", "-id")[:15]
    return render(request, "accounts/email_summaries.html", {
        "business": business, "summary": summary, "recipients": digest.recipients_for(business), "jobs": recent,
        "send_time": digest.send_time(), "weekly_day": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][digest.weekly_day()],
    })


@require_POST
@login_required
def email_summary_test(request):
    """Queue a summary for today right now, sent by the worker within a minute (or straight away when asked to)."""
    business = get_business(request)
    summary, _ = EmailSummary.objects.get_or_create(business=business)
    if not digest.recipients_for(business):
        messages.error(request, "There is no email address to send to. Add one below, or add an email to your own account.")
        return redirect("email_summaries")
    frequency = summary.frequency if summary.frequency != "off" else "daily"
    stamp = timezone.now().strftime("%H%M%S")
    job, _ = jobs.enqueue(f"digest-test:{business.pk}:{timezone.localdate().isoformat()}:{stamp}", "digest", business,
                          {"frequency": frequency, "day": timezone.localdate().isoformat()})
    if summary.frequency == "off":
        # a test must work while summaries are off: the handler skips when off, so send directly instead
        BackgroundJob.objects.filter(pk=job.pk).delete()
        try:
            digest.send(business, "daily", timezone.localdate(), digest.recipients_for(business))
        except Exception as exc:  # noqa: BLE001
            messages.error(request, f"The test email could not be sent: {type(exc).__name__}. Check the email settings.")
        else:
            messages.success(request, "Test summary sent.")
    else:
        jobs.run_one()
        messages.success(request, "Test summary queued; it is sent as soon as the worker picks it up (see Recent activity below).")
    return redirect("email_summaries")


@require_POST
@login_required
def job_retry(request, pk):
    business = get_business(request)
    job = get_object_or_404(BackgroundJob, pk=pk, business=business)
    if jobs.retry(job):
        messages.success(request, "Queued again.")
    return redirect("email_summaries")
