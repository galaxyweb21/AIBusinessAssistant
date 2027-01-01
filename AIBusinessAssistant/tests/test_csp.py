from django.test import TestCase, override_settings
from django.urls import reverse


def csp_policy(response):
    """The policy, whether it is sent enforcing or report-only."""
    return response.get("Content-Security-Policy") or response["Content-Security-Policy-Report-Only"]


class CSPTests(TestCase):
    def test_policy_is_enforced_by_default(self):
        response = self.client.get(reverse("healthz"))
        policy = response["Content-Security-Policy"]
        self.assertNotIn("Content-Security-Policy-Report-Only", response)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertIn("object-src 'none'", policy)
        self.assertNotIn("cdn.jsdelivr.net", policy)  # all scripts are served locally

    @override_settings(CSP_MODE="report-only")
    def test_report_only_mode_is_available_for_troubleshooting(self):
        response = self.client.get(reverse("healthz"))
        self.assertIn("frame-ancestors 'none'", response["Content-Security-Policy-Report-Only"])
        self.assertNotIn("Content-Security-Policy", response)

    @override_settings(CSP_MODE="off")
    def test_can_be_switched_off(self):
        response = self.client.get(reverse("healthz"))
        self.assertNotIn("Content-Security-Policy", response)
        self.assertNotIn("Content-Security-Policy-Report-Only", response)

    def test_login_page_still_renders(self):
        self.assertEqual(self.client.get(reverse("user-login")).status_code, 200)

    def test_report_endpoint_accepts_reports_and_rejects_get(self):
        body = '{"csp-report": {"violated-directive": "script-src", "blocked-uri": "https://evil.example"}}'
        with self.assertLogs("csp", level="WARNING") as logs:
            response = self.client.post(reverse("csp-report"), body, content_type="application/csp-report")
        self.assertEqual(response.status_code, 204)
        self.assertIn("evil.example", logs.output[0])
        self.assertEqual(self.client.get(reverse("csp-report")).status_code, 405)

    def test_garbage_report_does_not_error(self):
        response = self.client.post(reverse("csp-report"), "not json", content_type="application/csp-report")
        self.assertEqual(response.status_code, 204)


class CSPNonceTests(TestCase):
    NONCE_RE = r"'nonce-([A-Za-z0-9_-]{16,})'"

    def _policy_nonce(self, response):
        import re
        policy = csp_policy(response)
        match = re.search(self.NONCE_RE, policy)
        self.assertIsNotNone(match, policy)
        return policy, match.group(1)

    def test_script_src_uses_nonce_not_unsafe_inline(self):
        policy, _ = self._policy_nonce(self.client.get(reverse("user-login")))
        script_src = [d for d in policy.split("; ") if d.startswith("script-src ")][0]
        self.assertNotIn("'unsafe-inline'", script_src)
        self.assertIn("script-src-attr 'none'", policy)

    def test_nonce_is_unique_per_request(self):
        _, a = self._policy_nonce(self.client.get(reverse("user-login")))
        _, b = self._policy_nonce(self.client.get(reverse("user-login")))
        self.assertNotEqual(a, b)

    def test_inline_scripts_carry_the_header_nonce(self):
        import re
        from AIBusinessAssistant.tests.helpers import PASSWORD, make_tenant
        user, _ = make_tenant("nonce")
        self.client.login(username=user.username, password=PASSWORD)
        for name in ("index", "sales", "view_inventory"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200, name)
            _, nonce = self._policy_nonce(response)
            html = response.content.decode()
            bare = [t for t in re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", html)
                    if "application/json" not in t and f'nonce="{nonce}"' not in t]
            self.assertEqual(bare, [], f"{name}: inline <script> without the request nonce")

    @override_settings(CSP_MODE="enforce")
    def test_enforce_mode_emits_enforcing_header(self):
        from django.test import Client
        response = Client().get(reverse("healthz"))
        self.assertIn("Content-Security-Policy", response)
        self.assertNotIn("Content-Security-Policy-Report-Only", response)


class NoInlineHandlersTests(TestCase):
    def test_templates_and_scripts_have_no_inline_event_handlers(self):
        import re
        from pathlib import Path
        from django.conf import settings

        pat = re.compile(r"""\son[a-z]+\s*=\s*["']""")
        bad = []
        for sub, exts in (("templates", {".html"}), ("static/js", {".js"})):
            for p in (Path(settings.BASE_DIR) / sub).rglob("*"):
                if p.suffix in exts and "min" not in p.name and "jquery" not in p.name.lower():
                    for i, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                        if pat.search(line):
                            bad.append(f"{p.name}:{i}")
        self.assertEqual(bad, [], "use data-action/data-* attributes handled by static/js/actions.js")

    def test_actions_script_is_loaded_on_base_and_standalone_pages(self):
        from pathlib import Path
        from django.conf import settings
        root = Path(settings.BASE_DIR) / "templates"
        for name in ("base/js.html", "sales/receipt.html", "sales/proforma_invoice.html"):
            self.assertIn("js/actions.js", (root / name).read_text(encoding="utf-8"), name)
