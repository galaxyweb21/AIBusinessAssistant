"""Login brute-force protection (cache-backed; shared across workers when CACHE_URL is set)."""
import hashlib

from django.conf import settings
from django.contrib.auth import views as auth_views
from django.core.cache import cache
from django.core.exceptions import ValidationError

from accounts.utils import get_client_ip


def _key(request, username):
    raw = f"{get_client_ip(request) or '-'}|{(username or '').strip().lower()}"
    return "login-fail:" + hashlib.sha256(raw.encode()).hexdigest()


class ThrottledLoginView(auth_views.LoginView):
    """Drop-in LoginView that locks an (IP, username) pair after repeated failures.

    Successful logins clear the counter. Correct credentials are NOT honoured
    while locked, so a brute-forcer cannot tell when they guessed right.
    """

    def _limits(self):
        return (
            getattr(settings, "LOGIN_MAX_FAILURES", 10),
            getattr(settings, "LOGIN_FAILURE_WINDOW_SECONDS", 900),
        )

    def post(self, request, *args, **kwargs):
        max_failures, _ = self._limits()
        username = request.POST.get("username", "")
        if max_failures and cache.get(_key(request, username), 0) >= max_failures:
            form = self.get_form()
            form.add_error(None, ValidationError(
                "Too many failed sign-in attempts. Please wait a few minutes and try again.",
                code="throttled",
            ))
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        max_failures, window = self._limits()
        if max_failures:
            key = _key(self.request, self.request.POST.get("username", ""))
            if cache.add(key, 1, window) is False:
                try:
                    cache.incr(key)
                except ValueError:  # expired between add() and incr()
                    cache.set(key, 1, window)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(_key(self.request, self.request.POST.get("username", "")))
        return super().form_valid(form)
