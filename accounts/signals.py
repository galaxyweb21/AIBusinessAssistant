"""Sign-in / sign-out audit trail. Never records passwords."""
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.db import DatabaseError
from django.dispatch import receiver

from accounts.utils import get_client_ip


def _log(user, action, description, request):
    from accounts.models import AuditLog
    try:
        AuditLog.objects.create(user=user, action=action, description=description[:500],
                                ip_address=get_client_ip(request) if request else None)
    except DatabaseError:       # logging must never break signing in
        pass


@receiver(user_logged_in)
def _logged_in(sender, request, user, **kwargs):
    _log(user, "Login", f"{user.get_username()} signed in", request)
    _two_factor_state(request, user)


def _two_factor_state(request, user):
    """Mark the new session: password-only until the second step is done, or "must enrol" for required roles."""
    if request is None or not hasattr(request, "session"):
        return
    from accounts import twofactor as tf
    from accounts.models import TwoFactor
    request.session.pop(tf.SESSION_OK, None)
    request.session.pop(tf.SESSION_ENROL, None)
    try:
        if TwoFactor.objects.filter(user=user, enabled=True).exists():
            request.session[tf.SESSION_OK] = False
        elif tf.role_requires(user):
            request.session[tf.SESSION_ENROL] = True
    except DatabaseError:
        pass


@receiver(user_logged_out)
def _logged_out(sender, request, user, **kwargs):
    if user is not None:
        _log(user, "Logout", f"{user.get_username()} signed out", request)


@receiver(user_login_failed)
def _failed(sender, credentials, request=None, **kwargs):
    name = str((credentials or {}).get("username", ""))[:150]
    user = get_user_model().objects.filter(username=name).first()   # attach to the real account so its business can see it
    _log(user, "Login Failed", f"Failed sign-in for \u201c{name}\u201d", request)
