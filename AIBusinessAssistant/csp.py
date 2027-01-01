"""Content-Security-Policy, enforced by default.

Every inline <script> carries a per-request nonce (``{{ csp_nonce }}``) and
inline event attributes are forbidden (``script-src-attr 'none'``): UI actions
use ``data-action``/``data-*`` attributes handled by static/js/actions.js.
Inline *styles* are still allowed. The policy also blocks framing, plugin
objects, base-tag hijacking and foreign form targets. Violations are logged via /csp-report/.

CSP_MODE: "enforce" (default) | "report-only" (log only, for troubleshooting) | "off"
CSP_EXTRA_SCRIPT_SRC / CSP_EXTRA_CONNECT_SRC: space-separated extra hosts.
"""
import json
import logging
import secrets

from django.conf import settings
from django.http import HttpResponse, HttpResponseNotAllowed
from django.views.decorators.csrf import csrf_exempt

logger = logging.getLogger("csp")

REPORT_PATH = "/csp-report/"
MAX_REPORT_BYTES = 8 * 1024


def make_nonce():
    return secrets.token_urlsafe(16)


def build_policy(nonce=""):
    extra_script = getattr(settings, "CSP_EXTRA_SCRIPT_SRC", "")
    extra_connect = getattr(settings, "CSP_EXTRA_CONNECT_SRC", "")
    directives = [
        "default-src 'self'",
        " ".join(filter(None, [
            "script-src 'self'",
            f"'nonce-{nonce}'" if nonce else "'unsafe-inline'",
            extra_script,
        ])),
        "script-src-attr 'none'",
        "worker-src 'self'",               # the offline speech engine's worker is a same-origin file
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' data: https://fonts.gstatic.com",
        "img-src 'self' data: blob: https:",
        f"connect-src 'self' {extra_connect}".strip(),
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
        f"report-uri {REPORT_PATH}",
    ]
    return "; ".join(directives)


class CSPMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        mode = str(getattr(settings, "CSP_MODE", "enforce")).lower()
        self.header = {
            "enforce": "Content-Security-Policy",
            "report-only": "Content-Security-Policy-Report-Only",
        }.get(mode)

    def __call__(self, request):
        nonce = make_nonce() if self.header else ""
        request.csp_nonce = nonce
        response = self.get_response(request)
        if self.header and self.header not in response:
            response[self.header] = build_policy(nonce)
        return response


def csp_nonce(request):
    """Context processor: ``{{ csp_nonce }}`` for inline <script nonce="...">."""
    return {"csp_nonce": getattr(request, "csp_nonce", "")}


@csrf_exempt  # browsers post violation reports without cookies/tokens
def csp_report(request):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    body = request.body[:MAX_REPORT_BYTES]
    try:
        report = json.loads(body.decode("utf-8", "replace"))
        report = report.get("csp-report", report)
        logger.warning(
            "CSP violation: directive=%s blocked=%s document=%s",
            str(report.get("violated-directive") or report.get("effectiveDirective"))[:100],
            str(report.get("blocked-uri") or report.get("blockedURL"))[:200],
            str(report.get("document-uri") or report.get("documentURL"))[:200],
        )
    except (ValueError, AttributeError):
        logger.warning("CSP violation report could not be parsed")
    return HttpResponse(status=204)
