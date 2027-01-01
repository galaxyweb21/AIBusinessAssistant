"""Ending a person's sign-ins from the server side (sign out everywhere, deactivated staff)."""
from django.conf import settings
from django.contrib.sessions.models import Session
from django.utils import timezone


def end_user_sessions(user, keep_key=None):
    """Delete every live session that belongs to ``user`` (except ``keep_key``). Returns how many were ended.

    Works with the database session engine (the default here). With another engine nothing can be listed, so 0 is returned
    and the caller still logs out the current browser.
    """
    if getattr(settings, "SESSION_ENGINE", "django.contrib.sessions.backends.db") != "django.contrib.sessions.backends.db":
        return 0
    ended = 0
    want = str(user.pk)
    for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        if session.session_key == keep_key:
            continue
        if session.get_decoded().get("_auth_user_id") == want:
            session.delete()
            ended += 1
    return ended
