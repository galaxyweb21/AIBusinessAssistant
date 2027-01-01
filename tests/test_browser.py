"""Headless-browser smoke tests for the screens that are hardest to test with the Django client:
voice control and the point of sale. They run a real Chromium against a live server with the
Content-Security-Policy ENFORCED, so they also catch inline scripts/handlers that would be blocked.

Skipped automatically when Playwright/Chromium is not installed (pip install -r requirements-dev.txt
&& playwright install chromium). Speech recognition is replaced by a fake that the test "speaks" into.
"""
import os
import re

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.urls import reverse

from .helpers import PASSWORD, make_customer, make_product, make_tenant

os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")  # sync Playwright next to the ORM

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

FAKE_SPEECH = """
window.__violations = [];
document.addEventListener('securitypolicyviolation', e => window.__violations.push(e.violatedDirective + ' ' + e.blockedURI));
class FakeRec {
  constructor() { window.__rec = this; }
  start() { this.started = true; if (this.onstart) this.onstart(); }
  stop() { if (this.onend) this.onend(); }
  abort() {}
}
window.SpeechRecognition = FakeRec;
// text: a string, or an array of alternative transcripts (best first) like a real engine returns
window.__say = function (text) {
  const alts = [].concat(text).map(t => ({ transcript: t }));
  window.__rec.onresult({ resultIndex: 0, results: [ Object.assign(alts, { isFinal: true }) ] });
};
"""


@override_settings(CSP_MODE="enforce", DEBUG=False, SECURE_SSL_REDIRECT=False, VOICE_CONTROL_ENABLED=True)
class BrowserTests(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pw = cls.browser = None
        if sync_playwright is None:
            return
        try:
            cls.pw = sync_playwright().start()
            cls.browser = cls.pw.chromium.launch()
        except Exception:  # noqa: BLE001 - no browser binary available
            if cls.pw:
                cls.pw.stop()
            cls.pw = cls.browser = None

    @classmethod
    def tearDownClass(cls):
        if cls.browser:
            cls.browser.close()
        if cls.pw:
            cls.pw.stop()
        super().tearDownClass()

    def setUp(self):
        if not self.browser:
            self.skipTest("Playwright/Chromium not available")
        self.user, self.business = make_tenant("browser")
        make_product(self.business, "Blue Soap", stock=20, price="4.50")
        make_product(self.business, "Water", stock=20, price="1.00")
        make_customer(self.business, "Kofi")
        self.context = self.browser.new_context(viewport={"width": 1366, "height": 900})
        self.context.add_init_script(FAKE_SPEECH)
        # Third-party web fonts are irrelevant here and only slow the page load down.
        self.context.route(re.compile(r"https://fonts\.(googleapis|gstatic)\.com/.*"), lambda route: route.abort())
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.posts = []
        self.page.on("response", lambda r: self.posts.append((r.status, r.url)) if r.request.method == "POST" else None)
        self.addCleanup(self.context.close)
        # The POS asks "clear the cart?" with a native confirm(); accept it like a user would.
        self.page.on("dialog", lambda dialog: dialog.accept())
        self._login()

    # -- helpers -----------------------------------------------------------------
    def url(self, name):
        return self.live_server_url + reverse(name)

    def _login(self):
        p = self.page
        p.goto(self.live_server_url + "/")
        p.fill("form input[type=text]", self.user.username)
        p.fill("form input[type=password]", PASSWORD)
        p.click("form button[type=submit]")
        p.wait_for_load_state("networkidle")
        self.assertNotEqual(p.url.rstrip("/"), self.live_server_url)

    def enable_voice(self):
        p = self.page
        p.click("#voiceNavBtn")
        p.click("[role=dialog][aria-label='Enable voice control'] button:has-text('Enable')")
        p.wait_for_function("() => window.__rec && window.__rec.started")

    def say(self, text):
        self.page.evaluate("t => window.__say(t)", text)

    def wait_cart(self, count):
        """Wait until the cart has ``count`` lines; the failure message shows what the page said."""
        try:
            self.page.wait_for_function(
                "n => document.querySelectorAll('#cartItems .cart-item').length === n", arg=count, timeout=8000)
        except Exception:  # noqa: BLE001
            state = self.page.evaluate(
                "() => ({status: (document.querySelector('.voice-nav-status')||{}).textContent,"
                " cart: [...document.querySelectorAll('#cartItems .cart-item')].map(e => e.textContent.trim().slice(0, 40)),"
                " confirm: !!document.getElementById('voiceNavConfirm')})")
            self.fail(f"cart never reached {count} lines: {state}; js errors: {self.errors}")

    def assert_clean(self):
        self.assertEqual(self.page.evaluate("window.__violations"), [], "CSP violations")
        self.assertEqual(self.errors, [], "JavaScript errors")

    # -- tests -------------------------------------------------------------------
    def test_main_screens_load_without_js_errors_or_csp_violations(self):
        for name in ("index", "sales", "customers", "view_sales", "view_inventory"):
            self.page.goto(self.url(name))
            self.page.wait_for_load_state("networkidle")
            self.assert_clean()
        # icons come from the real Font Awesome webfont
        self.assertTrue(self.page.evaluate("document.fonts.check('900 16px \"Font Awesome 6 Free\"')"))

    def test_voice_button_consent_and_navigation(self):
        self.page.goto(self.url("sales"))
        self.page.wait_for_selector("#voiceNavBtn", state="visible")
        self.assertTrue(self.page.is_visible("#voiceNavBtn svg"), "mic icon must be visible")
        self.enable_voice()
        self.say("go to customers")
        self.page.wait_for_url("**" + reverse("customers"))
        # listening resumes on the next page without asking for consent again
        self.page.wait_for_function("() => window.__rec && window.__rec.started")
        self.say("help")
        self.page.wait_for_selector("#voiceNavHelp")
        self.page.keyboard.press("Escape")
        self.assertEqual(self.page.locator("#voiceNavHelp").count(), 0)
        self.assert_clean()

    def test_voice_uses_alternative_transcripts_and_sound_alikes(self):
        self.page.goto(self.url("sales"))
        self.enable_voice()
        # first guess is nonsense, the engine's second guess is right
        self.say(["go to the banana", "go to customers"])
        self.page.wait_for_url("**" + reverse("customers"))
        self.page.wait_for_function("() => window.__rec && window.__rec.started")
        # a single mis-heard word that merely sounds right
        self.say("go to inventri")
        self.page.wait_for_url("**" + reverse("view_inventory"))
        self.assert_clean()

    def test_voice_never_runs_destructive_commands(self):
        self.page.goto(self.url("sales"))
        self.enable_voice()
        for phrase in ("delete the customer", "refund the sale", "log out"):
            self.say(phrase)
        self.page.wait_for_timeout(300)
        self.assertIn(reverse("sales"), self.page.url)  # still logged in, still here

    def test_pos_cart_by_click_and_by_voice_with_confirmation(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        p.locator(".enterprise-product-card", has_text="Water").first.click()
        p.wait_for_selector("#cartItems .cart-item")
        self.assertEqual(p.locator("#cartItems .cart-item").count(), 1)
        # quantity buttons use delegated data-action handlers (no inline JS)
        p.locator("[data-action=increaseQty]").first.click()
        self.assertEqual(p.locator(".qty-value").first.inner_text().strip(), "2")
        p.locator("[data-action=decreaseQty]").first.click()
        self.assertEqual(p.locator(".qty-value").first.inner_text().strip(), "1")

        self.enable_voice()
        self.say("add blue soap")
        self.wait_cart(2)

        # clearing the cart needs a confirmation; any other speech cancels it
        self.say("clear the cart")
        p.wait_for_selector("#voiceNavConfirm")
        self.say("what is the weather")
        p.wait_for_function("() => !document.getElementById('voiceNavConfirm')")
        self.assertEqual(p.locator("#cartItems .cart-item").count(), 2)
        self.say("clear the cart")
        p.wait_for_selector("#voiceNavConfirm")
        self.say("confirm")
        self.wait_cart(0)
        self.assert_clean()

    def test_pos_sale_completes_and_opens_receipt_in_new_tab(self):
        from sales.models import Sale

        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        p.locator(".enterprise-product-card", has_text="Water").first.click()
        p.wait_for_selector("#cartItems .cart-item")
        self.enable_voice()
        # accent mis-hearings: "cache" for cash, "sail" for sale
        self.say("pay with cache")
        self.say("exact amount")
        self.say("complete the sail")
        p.wait_for_selector("#voiceNavConfirm")
        with self.context.expect_page() as popup:
            self.say("confirm")
        receipt = popup.value
        # the tab is opened blank inside the click gesture, then navigated to the receipt
        try:
            # (Playwright string predicates use eval(), which our strict CSP rightly forbids.)
            receipt.wait_for_url(re.compile(r"/sales/receipt/"), timeout=20000)
        except Exception:  # noqa: BLE001
            self.fail(f"receipt tab never navigated; POSTs: {self.posts}; sales: {Sale.objects.count()}; "
                      f"pages: {[x.url for x in self.context.pages]}")
        receipt.wait_for_load_state()
        self.assertEqual(Sale.objects.filter(business=self.business).count(), 1)
        self.assertIn("receipt", receipt.url.lower())
        self.wait_cart(0)
        self.assert_clean()
