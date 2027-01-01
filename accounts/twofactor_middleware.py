"""Keeps a password-only session away from the app until the second step is done."""
from urllib.parse import quote

from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

from accounts import twofactor as tf

_OPEN_PREFIXES = ("/static/", "/media/", "/healthz", "/csp-report/", "/logout/", "/i18n/")


class TwoFactorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and not request.path.startswith(_OPEN_PREFIXES):
            session = request.session
            if session.get(tf.SESSION_OK, True) is False:
                if request.path != reverse("two_factor_verify"):
                    return self._send(request, "two_factor_verify", "Two-factor verification required.")
            elif session.get(tf.SESSION_ENROL):
                manage = reverse("two_factor")
                if not request.path.startswith(manage):
                    return self._send(request, "two_factor", "Your role needs two-factor sign-in. Set it up to continue.")
        return self.get_response(request)

    @staticmethod
    def _send(request, url_name, message):
        if request.path.startswith("/api/") or request.headers.get("x-requested-with") == "XMLHttpRequest" \
                or "application/json" in request.headers.get("accept", ""):
            return JsonResponse({"error": message}, status=403)
        target = reverse(url_name)
        if request.method == "GET" and request.path != target:
            target += "?next=" + quote(request.get_full_path(), safe="/")
        return redirect(target)
