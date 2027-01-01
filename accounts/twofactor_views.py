"""Pages for the second sign-in step: verify, set up / manage, disable, new recovery codes."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from accounts import twofactor as tf
from accounts.models import AuditLog, TwoFactor
from accounts.utils import get_client_ip


def _audit(request, action, text):
    try:
        AuditLog.objects.create(user=request.user, action=action, description=text[:500], ip_address=get_client_ip(request))
    except Exception:  # noqa: BLE001 - never block sign-in on logging
        pass


def _record(user):
    return TwoFactor.objects.filter(user=user).first()


def _safe_next(request):
    nxt = request.POST.get("next") or request.GET.get("next") or ""
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return nxt
    return reverse("index")


def _accept(two_factor, code):
    """True if ``code`` is a valid authenticator code (burned) or an unused recovery code (burned)."""
    step = tf.check_code(tf.decrypt(two_factor.secret_enc), code, two_factor.last_step)
    if step is not None:
        two_factor.last_step = step
        two_factor.save(update_fields=["last_step"])
        return "code"
    if tf.use_recovery_code(two_factor, code):
        return "recovery"
    return None


@never_cache
@login_required
def verify(request):
    record = _record(request.user)
    if record is None or not record.enabled or request.session.get(tf.SESSION_OK, True):
        return redirect(_safe_next(request))
    error = None
    if request.method == "POST":
        if tf.locked_out(request.user):
            error = "Too many wrong codes. Wait a few minutes and try again."
        else:
            how = _accept(record, request.POST.get("code", ""))
            if how:
                tf.clear_failures(request.user)
                request.session[tf.SESSION_OK] = True
                if how == "recovery":
                    left = len(record.recovery_hashes)
                    _audit(request, "2FA Recovery Code Used", f"{request.user.get_username()} signed in with a recovery code ({left} left)")
                    messages.warning(request, f"You signed in with a recovery code. {left} left - make new ones in Two-factor sign-in.")
                return redirect(_safe_next(request))
            tf.note_failure(request.user)
            _audit(request, "2FA Failed", f"Wrong two-factor code for {request.user.get_username()}")
            error = "That code isn't right. Check the app and try again."
    return render(request, "accounts/twofactor_verify.html", {"error": error, "next": request.GET.get("next", "")})


@never_cache
@login_required
def manage(request):
    """Set up (scan + confirm), or see status when it is already on."""
    record = _record(request.user)
    if record and record.enabled:
        return render(request, "accounts/twofactor_manage.html", {"record": record, "codes_left": len(record.recovery_hashes),
                                                                  "required": tf.role_requires(request.user)})
    if record is None:
        record = TwoFactor.objects.create(user=request.user, secret_enc=tf.encrypt(tf.new_secret()))
    secret = tf.decrypt(record.secret_enc)
    error = None
    if request.method == "POST":
        if tf.locked_out(request.user):
            error = "Too many wrong codes. Wait a few minutes and try again."
        else:
            step = tf.check_code(secret, request.POST.get("code", ""), record.last_step)
            if step is None:
                tf.note_failure(request.user)
                error = "That code isn't right. Check the app and try again."
            else:
                tf.clear_failures(request.user)
                codes = tf.make_recovery_codes()
                record.enabled, record.enabled_at, record.last_step = True, timezone.now(), step
                record.recovery_hashes = tf.hash_codes(codes)
                record.save()
                request.session[tf.SESSION_OK] = True
                request.session.pop(tf.SESSION_ENROL, None)
                _audit(request, "2FA Enabled", f"{request.user.get_username()} turned on two-factor sign-in")
                return render(request, "accounts/twofactor_codes.html", {"codes": codes, "just_enabled": True})
    uri = tf.provisioning_uri(secret, request.user.get_username() or request.user.email)
    return render(request, "accounts/twofactor_setup.html", {
        "secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), "uri": uri, "qr": tf.qr_svg(uri), "error": error,
        "required": tf.role_requires(request.user)})


@require_POST
@login_required
def disable(request):
    record = _record(request.user)
    if record is None or not record.enabled or tf.role_requires(request.user):
        return redirect("two_factor")
    if tf.locked_out(request.user) or not request.user.check_password(request.POST.get("password", "")) \
            or not _accept(record, request.POST.get("code", "")):
        tf.note_failure(request.user)
        messages.error(request, "Couldn't turn it off: the password or code was wrong.")
        return redirect("two_factor")
    record.delete()
    tf.clear_failures(request.user)
    _audit(request, "2FA Disabled", f"{request.user.get_username()} turned off two-factor sign-in")
    messages.success(request, "Two-factor sign-in is off.")
    return redirect("two_factor")


@require_POST
@login_required
def new_recovery_codes(request):
    record = _record(request.user)
    if record is None or not record.enabled:
        return redirect("two_factor")
    if tf.locked_out(request.user) or not _accept(record, request.POST.get("code", "")):
        tf.note_failure(request.user)
        messages.error(request, "That code isn't right, so the recovery codes were not changed.")
        return redirect("two_factor")
    codes = tf.make_recovery_codes()
    record.recovery_hashes = tf.hash_codes(codes)
    record.save(update_fields=["recovery_hashes"])
    _audit(request, "2FA Recovery Codes Renewed", f"{request.user.get_username()} made new recovery codes")
    return render(request, "accounts/twofactor_codes.html", {"codes": codes, "just_enabled": False})
