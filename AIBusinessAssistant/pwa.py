"""Makes the till installable and usable without internet: web app manifest and the service worker.

The service worker must be served from the site root so it can cover the whole app, so it has its own URL
instead of living under /static/. It only ever touches same-origin GET requests; it never caches a POST.
"""
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

SW_FILE = Path(settings.BASE_DIR) / "static" / "js" / "sw.js"


@never_cache
@require_GET
def service_worker(request):
    code = SW_FILE.read_text(encoding="utf-8")
    code = code.replace("__POS_URL__", reverse("sales")).replace("__LOGIN_URL__", reverse("user-login"))
    code = code.replace("__LOGOUT_URL__", reverse("user-logout")).replace("__STATIC_URL__", settings.STATIC_URL)
    response = HttpResponse(code, content_type="application/javascript; charset=utf-8")
    response["Service-Worker-Allowed"] = "/"
    return response


@require_GET
def manifest(request):
    data = {
        "name": "Business Assistant",
        "short_name": "Till",
        "description": "Point of sale that keeps working without internet.",
        "start_url": reverse("sales"),
        "scope": "/",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#4f46e5",
        "icons": [
            {"src": static("img/pwa-192.png"), "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": static("img/pwa-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
    }
    return JsonResponse(data, content_type="application/manifest+json")
