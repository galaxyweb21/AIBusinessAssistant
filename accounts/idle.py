"""Sign people out after a period of inactivity, and the small views the browser uses to stay signed in."""
import time
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from accounts.audit import record
from accounts.sessions import end_user_sessions

SESSION_KEY = "last_seen"
_OPEN_PREFIXES = ("/static/", "/media/", "/healthz", "/csp-report/", "/logout/", "/i18n/")


def idle_seconds():
    return int(float(getattr(settings, "SESSION_IDLE_TIMEOUT_MINUTES", 0) or 0) * 60)


def wants_json(request):
    return (request.path.startswith("/api/") or request.headers.get("x-requested-with") == "XMLHttpRequest"
            or "application/json" in request.headers.get("accept", ""))


class IdleTimeoutMiddleware:
    """After SESSION_IDLE_TIMEOUT_MINUTES without any activity the next request signs the user out (0 = off)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        limit = idle_seconds()
        user = getattr(request, "user", None)
        if limit and user is not None and user.is_authenticated and not request.path.startswith(_OPEN_PREFIXES):
            now, last = int(time.time()), request.session.get(SESSION_KEY)
            if last is not None and now - last > limit:
                try:
                    record(request, "Session Timed Out", f"{user.get_username()} was signed out after {limit // 60} minutes without activity")
                except Exception:  # noqa: BLE001 - never block the sign-out on logging
                    pass
                logout(request)
                if wants_json(request):
                    return JsonResponse({"error": "Your session expired. Please sign in again.", "login_url": reverse("user-login")}, status=401)
                messages.info(request, "You were signed out because the app was idle. Please sign in again.")
                target = reverse("user-login")
                if request.method == "GET":
                    target += "?next=" + quote(request.get_full_path(), safe="/")
                return redirect(target)
            if last is None or now - last >= min(30, max(1, limit // 4)):      # write at most every 30 s (less for tiny limits), not on every request
                request.session[SESSION_KEY] = now
        return self.get_response(request)


def session_guard(request):
    """Template context: how long the idle timeout is (minutes), 0 when off."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    return {"session_idle_minutes": float(getattr(settings, "SESSION_IDLE_TIMEOUT_MINUTES", 0) or 0)}


@never_cache
def keepalive(request):
    """The browser pings this while the person is working (till, voice) without loading pages. Passing the middleware renews the session."""
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Please sign in again.", "login_url": reverse("user-login")}, status=401)
    return HttpResponse(status=204)


@require_POST
def end_all(request):
    """Sign out of every device, this one included."""
    if request.user.is_authenticated:
        user = request.user
        n = end_user_sessions(user)
        record(request, "Signed Out Everywhere", f"{user.get_username()} signed out of all devices ({n} session(s) ended)")
        logout(request)
        messages.success(request, "You were signed out of all devices.")
    return redirect("user-login")
