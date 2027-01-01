"""Headless-browser smoke tests for the screens that are hardest to test with the Django client:
voice control and the point of sale. They run a real Chromium against a live server with the
Content-Security-Policy ENFORCED, so they also catch inline scripts/handlers that would be blocked.

Skipped automatically when Playwright/Chromium is not installed (pip install -r requirements-dev.txt
&& playwright install chromium). Speech recognition is replaced by a fake that the test "speaks" into.
"""
import os
import re

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings, tag
from django.urls import reverse

from inventory.models import Inventory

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
// Fake text-to-speech: records what would be spoken; the test decides when an utterance "ends".
window.__spoken = [];
window.SpeechSynthesisUtterance = function (text) { this.text = text; };
Object.defineProperty(window, 'speechSynthesis', { configurable: true, value: {
  speak(u) { window.__spoken.push(u.text); window.__utterance = u; if (u.onstart) u.onstart(); if (!window.__holdSpeech) setTimeout(() => u.onend && u.onend(), 5); },
  cancel() {}
} });
// text: a string, or an array of alternative transcripts (best first) like a real engine returns
window.__partial = function (text) {
  const alts = [{ transcript: text }];
  window.__rec.onresult({ resultIndex: 0, results: [ Object.assign(alts, { isFinal: false }) ] });
};
window.__say = function (text) {
  const alts = [].concat(text).map(t => ({ transcript: t }));
  window.__rec.onresult({ resultIndex: 0, results: [ Object.assign(alts, { isFinal: true }) ] });
};
"""


@override_settings(CSP_MODE="enforce", DEBUG=False, SECURE_SSL_REDIRECT=False, VOICE_CONTROL_ENABLED=True)
@tag("browser")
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

    def _login(self, via_form=False):
        """Sign in. By default the session cookie is made directly (fast); ``via_form=True`` types into the real login form."""
        p = self.page
        if via_form:
            p.goto(self.live_server_url + "/")
            p.fill("form input[type=text]", self.user.username)
            p.fill("form input[type=password]", PASSWORD)
            p.click("form button[type=submit]")
            p.wait_for_load_state("networkidle")
        else:
            from django.conf import settings
            from django.test import Client
            client = Client()
            self.assertTrue(client.login(username=self.user.username, password=PASSWORD))
            self.context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value": client.cookies[settings.SESSION_COOKIE_NAME].value,
                                       "url": self.live_server_url}])
            p.goto(self.url("index"))
            p.wait_for_load_state("domcontentloaded")
            self.assertTrue(p.url.rstrip("/").endswith(reverse("index").rstrip("/")), p.url)       # not bounced to the login page
        self.assertNotEqual(p.url.rstrip("/"), self.live_server_url)

    def enable_voice(self):
        p = self.page
        p.click("#voiceNavBtn")
        p.click("[role=dialog][aria-label='Enable voice control'] button:has-text('Enable')")
        p.wait_for_function("() => window.__rec && window.__rec.started")

    def enable_voice_without_start(self):
        p = self.page
        p.click("#voiceNavBtn")
        p.click("[role=dialog][aria-label='Enable voice control'] button:has-text('Enable')")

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

    def test_chat_labels_where_each_answer_came_from(self):
        p = self.page
        p.goto(self.url("index"))
        p.wait_for_load_state("networkidle")
        p.fill("#chatInput", "how do I add a product")
        p.click("#sendBtn")
        p.wait_for_function("() => document.querySelector('#chatBox .db-chat-source.records')", timeout=10000)
        label = p.inner_text("#chatBox .db-chat-source.records")
        self.assertIn("From your business records", label)
        self.assert_clean()

    def test_ask_about_this_page_opens_the_chat_and_asks(self):
        p = self.page
        p.goto(self.url("view_inventory"))
        p.wait_for_load_state("networkidle")
        p.click("#askAi summary")
        p.click("#askAi a:has-text('Which items are low?')")
        p.wait_for_function("() => document.querySelector('#chatBox .db-chat-source.records')", timeout=12000)
        self.assertIn("Which products are running low on stock?", p.inner_text("#chatBox"))
        self.assertNotIn("ask=", p.url)                       # the address is tidied after asking
        self.assert_clean()

    def test_sales_pages_fit_a_phone_screen(self):
        """No sideways scrolling; Sales History rows become cards whose amount/status/actions are all on screen."""
        from decimal import Decimal
        from sales.models import Sale
        for _ in range(3):
            Sale.objects.create(business=self.business, status="Completed", total=Decimal("40"), payment_method="Cash")
        p = self.page
        p.set_viewport_size({"width": 360, "height": 740})
        for name in ("sales", "view_sales"):
            p.goto(self.url(name))
            p.wait_for_load_state("networkidle")
            self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 360, name)
        # Sales History: every row's amount, status and receipt button sit inside the screen
        for selector in ("#salesTable tbody tr.sh-row .sh-amount", "#salesTable tbody tr.sh-row .sh-status",
                         "#salesTable tbody tr.sh-row .sh-icon-btn.receipt"):
            right = p.evaluate("s => Math.max(...[...document.querySelectorAll(s)].map(e => e.getBoundingClientRect().right))", selector)
            self.assertLessEqual(right, 360, selector)
        # the filter tabs are one swipeable row, not a wrapped block
        tops = p.evaluate("[...document.querySelectorAll('.sh-tab')].map(e => Math.round(e.getBoundingClientRect().top))")
        self.assertEqual(len(set(tops)), 1, tops)
        # Point of sale: the four figures fit as a 2 x 2 grid
        p.goto(self.url("sales"))
        p.wait_for_load_state("networkidle")
        kpi_right = p.evaluate("Math.max(...[...document.querySelectorAll('.pos-kpi')].map(e => e.getBoundingClientRect().right))")
        self.assertLessEqual(kpi_right, 360)
        self.assert_clean()

    def test_list_pages_become_cards_on_a_phone(self):
        """Customers, inventory and purchases show one labelled card per row, with nothing running off the screen."""
        from decimal import Decimal
        from inventory.models import Purchase, Supplier
        supplier = Supplier.objects.create(business=self.business, name="Acme Wholesale Distributors")
        Purchase.objects.create(business=self.business, supplier=supplier, reference_number="P1", purchase_order_number="PO-M1",
                                total_cost=Decimal("500"), paid_amount=Decimal("0"), payment_status="pending", status="ordered")
        p = self.page
        p.set_viewport_size({"width": 360, "height": 740})
        for name, table in (("customers", "#custTable"), ("view_inventory", "#inventoryTable"), ("purchase_list", "table.mobile-cards")):
            p.goto(self.url(name))
            p.wait_for_load_state("networkidle")
            self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 360, name)
            self.assertEqual(p.evaluate("t => getComputedStyle(document.querySelector(t + ' thead')).display", table), "none", name)
            self.assertEqual(p.evaluate("t => getComputedStyle(document.querySelector(t + ' tbody tr')).display", table), "block", name)
            labels = p.evaluate("t => [...document.querySelectorAll(t + ' tbody tr:first-child td')].map(td => td.dataset.label)", table)
            self.assertTrue(all(labels), (name, labels))
        # on a desktop screen the same pages keep their normal table
        p.set_viewport_size({"width": 1366, "height": 800})
        p.goto(self.url("customers"))
        p.wait_for_load_state("networkidle")
        self.assertEqual(p.evaluate("getComputedStyle(document.querySelector('#custTable thead')).display"), "table-header-group")
        self.assert_clean()

    def test_status_filter_row_scrolls_and_keeps_the_chosen_tab_in_view(self):
        from decimal import Decimal
        from sales.models import Sale
        Sale.objects.create(business=self.business, status="Proforma", total=Decimal("10"), payment_method="Cash")
        p = self.page
        p.set_viewport_size({"width": 360, "height": 740})
        p.goto(self.url("view_sales") + "?tab=proforma")
        p.wait_for_load_state("networkidle")
        p.wait_for_timeout(300)
        self.assertTrue(p.evaluate("document.querySelector('.sh-tabs').classList.contains('can-scroll-left')"))   # scrolled to the last tab
        box = p.evaluate("(() => { const a = document.querySelector('.sh-tab.active').getBoundingClientRect(); return [a.left, a.right]; })()")
        self.assertGreaterEqual(box[0], 0)
        self.assertLessEqual(box[1], 360)
        # the search box is one box: the field paints no background of its own
        self.assertEqual(p.evaluate("getComputedStyle(document.querySelector('#salesSearch')).backgroundColor"), "rgba(0, 0, 0, 0)")
        self.assert_clean()

    def test_forms_and_cart_are_usable_on_a_phone(self):
        p = self.page
        p.set_viewport_size({"width": 360, "height": 740})
        # add product: nothing sideways, price fields two across, Save comes after the image/options cards
        p.goto(self.url("inventory"))
        p.wait_for_load_state("networkidle")
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 360)
        tops = p.evaluate("['id_cost_price', 'id_selling_price'].map(i => Math.round(document.getElementById(i).getBoundingClientRect().top))")
        self.assertEqual(tops[0], tops[1], "cost and selling price should sit side by side")
        save_top = p.evaluate("document.querySelector('.product-form-save').getBoundingClientRect().top + scrollY")
        options_top = p.evaluate("[...document.querySelectorAll('h5')].find(h => h.textContent.includes('Options')).getBoundingClientRect().top + scrollY")
        self.assertGreater(save_top, options_top)
        # the option switches are ordinary-sized checkboxes, not wide boxes
        self.assertLess(p.evaluate("document.getElementById('id_featured').getBoundingClientRect().width"), 40)
        # new purchase: a line item is a labelled card with every field on screen
        p.goto(self.url("create_purchase"))
        p.wait_for_load_state("networkidle")
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 360)
        for selector in ("#purchaseTable .qty", "#purchaseTable .cost", "#purchaseTable .discount", "#purchaseTable .expiry"):
            self.assertLessEqual(p.evaluate("s => document.querySelector(s).getBoundingClientRect().right", selector), 360, selector)
        # cart drawer: the Checkout button is not covered by the floating voice buttons
        p.goto(self.url("sales"))
        p.wait_for_load_state("networkidle")
        p.click(".product-item .enterprise-product-card >> nth=0")
        p.click(".pos-cart-bar")
        p.wait_for_function("() => document.body.classList.contains('pos-cart-open')")
        p.wait_for_timeout(400)
        checkout = p.evaluate("document.getElementById('openCheckoutBtn').getBoundingClientRect().bottom")
        mic = p.evaluate("document.getElementById('voiceNavBtn').getBoundingClientRect().top")
        self.assertLessEqual(checkout, mic)
        self.assert_clean()

    def test_every_main_page_fits_a_phone_screen(self):
        """No page may scroll sideways on a phone (tables, tab rows and card grids all stay inside the screen)."""
        p = self.page
        p.set_viewport_size({"width": 360, "height": 740})
        pages = ("index", "sales", "view_sales", "customers", "view_inventory", "inventory", "inventory_history", "expiry_dashboard",
                 "supplier_list", "purchase_list", "purchase_order_list", "create_purchase", "create_purchase_order", "goods_receipt_list",
                 "warehouse_list", "transfer_list", "category_list", "tax_list", "discount_list", "staff_list", "activity_log",
                 "business_profile", "product_aliases")
        wide = {}
        for name in pages:
            p.goto(self.url(name))
            p.wait_for_load_state("networkidle")
            width = p.evaluate("document.documentElement.scrollWidth")
            if width > 360:
                wide[name] = width
        self.assertEqual(wide, {})
        self.assert_clean()

    def test_activity_log_rows_are_labelled_cards_on_a_phone(self):
        p = self.page
        p.set_viewport_size({"width": 360, "height": 740})
        p.goto(self.url("activity_log"))
        p.wait_for_load_state("networkidle")
        labels = p.evaluate("[...document.querySelectorAll('table.mobile-cards tbody tr:first-child td')].map(td => td.dataset.label)")
        self.assertEqual(labels[:3], ["When", "Person", "Action"])
        # the Action column is text, not a row of buttons: its label is shown
        self.assertNotEqual(p.evaluate("getComputedStyle(document.querySelector('table.mobile-cards tbody td:nth-child(3)'), '::before').display"), "none")

    def test_record_pages_fit_a_phone_screen(self):
        """Receipt, purchase, purchase order, goods receipt, supplier, transfer, customer and product pages for a real record."""
        from decimal import Decimal
        from django.urls import reverse
        from inventory.models import (GoodsReceipt, GoodsReceiptItem, Purchase, PurchaseItem, PurchaseOrder, PurchaseOrderItem,
                                      StockTransfer, StockTransferItem, Supplier, Warehouse)
        from sales.models import Sale, SaleItem
        product = make_product(self.business, "Product with a rather long name", stock=20, price="12.50")
        customer = make_customer(self.business, "Ama Mensah")
        sale = Sale.objects.create(business=self.business, status="Completed", total=Decimal("25"), payment_method="Cash", customer=customer)
        SaleItem.objects.create(sale=sale, product=product, quantity=2, price=Decimal("12.50"), cost_price=Decimal("5"))
        supplier = Supplier.objects.create(business=self.business, name="Acme Wholesale Distributors")
        purchase = Purchase.objects.create(business=self.business, supplier=supplier, reference_number="P1", purchase_order_number="PO-R1",
                                           total_cost=Decimal("500"), paid_amount=Decimal("200"), payment_status="partial", status="ordered")
        PurchaseItem.objects.create(purchase=purchase, product=product, quantity=10, unit_cost=Decimal("50"))
        po = PurchaseOrder.objects.create(business=self.business, supplier=supplier, status="issued", reference_number="PO-R2")
        PurchaseOrderItem.objects.create(po=po, product=product, quantity=10, unit_cost=Decimal("50"))
        grn = GoodsReceipt.objects.create(business=self.business, purchase_order=po, purchase=purchase, status="draft")
        GoodsReceiptItem.objects.create(grn=grn, product=product, quantity=5, unit_cost=Decimal("50"))
        main = Warehouse.objects.create(business=self.business, name="Main store", is_default=True)
        branch = Warehouse.objects.create(business=self.business, name="Branch")
        transfer = StockTransfer.objects.create(business=self.business, source_warehouse=main, destination_warehouse=branch, status="in_transit")
        StockTransferItem.objects.create(transfer=transfer, product=product, quantity=3)
        pages = [("pos_receipt", [sale.pk]), ("update_sales", [sale.pk]), ("customers_purchase", [customer.pk]), ("update_customer", [customer.pk]),
                 ("update_inventory", [product.pk]), ("restock_inventory", [product.pk]), ("product_intelligence", [product.pk]),
                 ("supplier_detail", [supplier.pk]), ("view_purchase", [purchase.pk]), ("view_purchase_order", [po.pk]),
                 ("receive_purchase_order", [po.pk]), ("view_goods_receipt", [grn.pk]), ("transfer_detail", [transfer.pk])]
        p = self.page
        p.set_viewport_size({"width": 360, "height": 740})
        wide = {}
        for name, args in pages:
            p.goto(self.live_server_url + reverse(name, args=args))
            p.wait_for_load_state("networkidle")
            if p.evaluate("document.documentElement.scrollWidth") > 360:
                wide[name] = p.evaluate("document.documentElement.scrollWidth")
        self.assertEqual(wide, {})
        # receipt: the line total column is on screen (it used to be cut off)
        p.goto(self.live_server_url + reverse("pos_receipt", args=[sale.pk]))
        p.wait_for_load_state("networkidle")
        self.assertLessEqual(p.evaluate("Math.max(...[...document.querySelectorAll('.receipt-table th, .receipt-table td')].map(e => e.getBoundingClientRect().right))"), 360)
        # receiving goods: quantity, cost and expiry inputs are all inside the screen
        p.goto(self.live_server_url + reverse("receive_purchase_order", args=[po.pk]))
        p.wait_for_load_state("networkidle")
        for selector in ("#grnTable tbody input[type=number]", "#grnTable tbody input[type=date]"):
            self.assertLessEqual(p.evaluate("s => Math.max(...[...document.querySelectorAll(s)].map(e => e.getBoundingClientRect().right))", selector), 360, selector)
        self.assert_clean()

    def test_dark_mode_text_stays_readable(self):
        """Alerts, light badges, table heads and sidebar headings were unreadable or glaring in dark mode."""
        from decimal import Decimal
        from inventory.models import Purchase, Supplier
        supplier = Supplier.objects.create(business=self.business, name="Acme")
        Purchase.objects.create(business=self.business, supplier=supplier, reference_number="PD1", purchase_order_number="PO-D1",
                                total_cost=Decimal("10"), paid_amount=Decimal("0"), payment_status="pending", status="ordered")
        p = self.page
        p.add_init_script("localStorage.setItem('appTheme', 'dark')")
        ratio_js = """(sel) => {
            const lum = c => { const m = c.match(/[\\d.]+/g).map(Number); const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }; return .2126 * f(m[0]) + .7152 * f(m[1]) + .0722 * f(m[2]); };
            const el = document.querySelector(sel); if (!el) return null;
            let bg = null; for (let e = el; e; e = e.parentElement) { const c = getComputedStyle(e).backgroundColor; const a = c.match(/[\\d.]+/g); if ((a.length < 4 || +a[3] > .5)) { bg = c; break; } }
            const a = lum(getComputedStyle(el).color), b = lum(bg || 'rgb(11,18,32)');
            return (Math.max(a, b) + .05) / (Math.min(a, b) + .05); }"""
        p.goto(self.url("add_batch"))
        p.wait_for_load_state("networkidle")
        self.assertTrue(p.evaluate("document.documentElement.classList.contains('dark-mode')"))
        self.assertGreaterEqual(p.evaluate(ratio_js, ".alert-info"), 4.5)
        self.assertGreaterEqual(p.evaluate(ratio_js, ".alert-info strong"), 4.5)
        self.assertGreaterEqual(p.evaluate(ratio_js, ".modern-header"), 4.0)
        p.goto(self.url("purchase_list"))
        p.wait_for_load_state("networkidle")
        self.assertGreaterEqual(p.evaluate(ratio_js, ".badge.bg-warning"), 4.5)
        p.goto(self.url("staff_list"))
        p.wait_for_load_state("networkidle")
        head_bg = p.evaluate("getComputedStyle(document.querySelector('thead.bg-light th')).backgroundColor")
        self.assertNotIn(head_bg, ("rgb(248, 249, 250)", "rgb(255, 255, 255)"))
        self.assert_clean()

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

    def test_voice_nickname_adds_a_product_even_when_it_is_not_on_screen(self):
        from inventory.models import ProductAlias

        old = self.business.inventory_set.get(product_name="Blue Soap")
        ProductAlias.objects.create(business=self.business, product=old, alias="the blue one")
        for i in range(14):  # pushes Blue Soap onto the second page of the product grid
            make_product(self.business, f"Filler {i}", stock=5)
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.assertEqual(p.locator('.product-item[data-product-id="%d"]' % old.pk).count(), 0)
        self.enable_voice()
        self.say("add the blue one")
        self.wait_cart(1)
        self.assertIn("Blue Soap", p.locator("#cartItems .cart-item").first.inner_text())
        # and once it is in the cart, the nickname also works for removing it
        self.say("remove the blue one")
        self.wait_cart(0)
        self.assert_clean()

    def test_spoken_replies_are_opt_in_and_never_heard_by_the_microphone(self):
        p = self.page
        p.goto(self.url("sales"))
        self.enable_voice()
        p.wait_for_selector("#voiceNavSpeakBtn")
        # off by default: nothing is spoken
        self.say("total")
        p.wait_for_timeout(200)
        self.assertEqual(p.evaluate("window.__spoken"), [])
        # turn on with the button; the choice is remembered in the browser
        p.click("#voiceNavSpeakBtn")
        import os
        if os.environ.get("VOICE_SHOT"):
            p.screenshot(path=os.environ["VOICE_SHOT"])
        self.assertEqual(p.get_attribute("#voiceNavSpeakBtn", "aria-pressed"), "true")
        self.assertEqual(p.evaluate("localStorage.getItem('voiceNavSpeak')"), "1")
        p.wait_for_timeout(1200)   # the app's own "voice replies on" announcement mutes the mic briefly
        self.say("total")
        p.wait_for_function("() => window.__spoken.some(t => /^Total/.test(t))")
        # while the app is speaking, the microphone must ignore what it "hears" (its own voice)
        p.locator(".enterprise-product-card", has_text="Water").first.click()
        p.evaluate("window.__holdSpeech = true")
        self.say("total")
        p.wait_for_function("() => window.__spoken.length >= 3")
        self.say("clear the cart")
        p.wait_for_timeout(300)
        self.assertEqual(p.locator("#voiceNavConfirm").count(), 0, "speech heard during playback must be ignored")
        p.evaluate("() => { window.__holdSpeech = false; window.__utterance.onend(); }")
        p.wait_for_timeout(900)
        self.say("clear the cart")
        p.wait_for_selector("#voiceNavConfirm")
        # the confirmation prompt is read aloud, and "repeat that" says the last message again
        p.wait_for_function("() => window.__spoken.some(t => /confirm or cancel/.test(t))")
        self.say("cancel")
        before = p.evaluate("window.__spoken.length")
        self.say("repeat that")
        p.wait_for_function("n => window.__spoken.length > n", arg=before)
        # voice command turns it off again (after the mic's short mute window following speech)
        p.wait_for_timeout(2500)
        self.say("mute")
        p.wait_for_function("() => localStorage.getItem('voiceNavSpeak') === '0'")
        self.assert_clean()

    def test_voice_searches_and_filters_a_list_page(self):
        p = self.page
        make_customer(self.business, "Ama")
        p.goto(self.url("customers"))
        self.enable_voice()
        self.say("search customers for ama")
        p.wait_for_url(re.compile(r"search=ama"))
        self.assertIn("Ama", p.inner_text("table"))
        self.assertNotIn("Kofi", p.inner_text("table"))
        p.wait_for_function("() => window.__rec && window.__rec.started")   # voice resumes on the new page
        self.say("clear filter")
        p.wait_for_function("() => !location.search.includes('search=ama')")
        self.assertIn("Kofi", p.inner_text("table"))
        p.wait_for_function("() => window.__rec && window.__rec.started")
        # the sidebar's own menu search is only touched when asked for explicitly
        self.say("search the menu for stock")
        p.wait_for_function("() => document.getElementById('sidebarSearch').value === 'stock'")
        self.assert_clean()

    def test_voice_fills_a_form_but_only_submits_after_confirmation(self):
        p = self.page
        p.goto(self.url("create_supplier"))
        self.enable_voice()
        self.say("what fields")
        p.wait_for_function("() => /Fields:/.test(document.querySelector('.voice-nav-status').textContent)")
        p.wait_for_timeout(1200)          # the mic ignores sound just after the app speaks
        self.say("fill supplier name with kwame trading")
        self.say("enter phone zero two four double five one two three")
        self.say("type email kwame at example dot com")
        self.say("tick active box")
        p.wait_for_function("() => document.querySelector('input[name=email]').value === 'kwame@example.com'")
        self.assertEqual(p.input_value("input[name=name]"), "Kwame Trading")
        self.assertEqual(p.input_value("input[name=phone]"), "02455123")
        self.say("untick active box")
        p.wait_for_function("() => !document.querySelector('input[name=is_active]').checked")
        self.say("next field")
        self.say("clear supplier name field")
        p.wait_for_function("() => document.querySelector('input[name=name]').value === ''")
        self.say("fill supplier name with kwame trading")
        self.say("submit")
        p.wait_for_selector("#voiceNavConfirm")
        self.assertIn("create", p.url)           # nothing saved yet
        self.say("cancel")
        self.assertEqual(p.locator("#voiceNavConfirm").count(), 0)
        self.say("submit")
        p.wait_for_selector("#voiceNavConfirm")
        self.say("confirm")
        p.wait_for_function("() => !location.pathname.includes('create')")
        from inventory.models import Supplier
        self.assertTrue(Supplier.objects.filter(business=self.business, name="Kwame Trading", email="kwame@example.com").exists())
        self.assert_clean()

    def test_voice_describes_and_reads_pages_aloud(self):
        p = self.page
        p.goto(self.url("customers"))
        self.enable_voice()
        self.say("what is this page")
        p.wait_for_function("() => window.__spoken.some(t => /customer list/i.test(t))")
        p.wait_for_timeout(1200)          # the mic ignores sound just after the app speaks
        self.say("read the table")
        p.wait_for_function("() => window.__spoken.some(t => /Row 1: .*Kofi/.test(t))")
        # reading works even with spoken replies switched off, and "stop reading" silences it
        self.assertEqual(p.evaluate("localStorage.getItem('voiceNavSpeak')"), "0")
        p.wait_for_timeout(1200)
        self.say("read the page")
        p.wait_for_timeout(100)
        self.assertFalse(any("It has a form" in t for t in p.evaluate("window.__spoken")[:1]))
        self.say("stop reading")
        self.assert_clean()

    def test_voice_logout_asks_first_and_never_deletes(self):
        p = self.page
        p.goto(self.url("customers"))
        self.enable_voice()
        self.say("log out")
        p.wait_for_selector("#voiceNavConfirm")
        self.say("cancel")
        self.assertEqual(p.locator("#voiceNavConfirm").count(), 0)
        self.assertIn("/sales/customers", p.url)
        before = len(self.posts)
        self.say("click delete")
        p.wait_for_timeout(300)
        self.assertEqual(len(self.posts), before)
        self.say("log out")
        p.wait_for_selector("#voiceNavConfirm")
        self.say("confirm")
        p.wait_for_url(lambda u: "/sales/customers" not in u)
        p.goto(self.url("customers"))
        self.assertIn("next=", p.url, "after log out the customers page must ask for sign-in")

    def test_commands_can_be_typed_when_there_is_no_speech_recognition(self):
        p = self.page
        p.add_init_script("delete window.SpeechRecognition; delete window.webkitSpeechRecognition;")
        p.goto(self.url("sales"))
        p.wait_for_selector("#voiceNavBtn")
        self.assertEqual(p.inner_text("#voiceNavBtn .voice-nav-label"), "Type")
        p.click("#voiceNavBtn")
        p.fill("#voiceNavType input", "go to customers")
        p.keyboard.press("Enter")
        p.wait_for_url(re.compile(r"customers"))
        p.keyboard.press("Alt+Shift+K")
        p.fill("#voiceNavType input", "what is this page")
        p.keyboard.press("Enter")
        p.wait_for_function("() => /customer/i.test(document.querySelector('.voice-nav-status').textContent)")
        self.assert_clean()

    def test_offline_speech_uses_the_on_device_recogniser_when_available(self):
        p = self.page
        p.add_init_script("""
            window.__asked = [];
            window.SpeechRecognition.available = async (o) => { window.__asked.push(JSON.stringify(o)); return 'available'; };
            Object.defineProperty(window.SpeechRecognition.prototype, 'processLocally', { configurable: true, writable: true, value: false });
            localStorage.setItem('voiceNavLocal', '1');
        """)
        p.goto(self.url("sales"))
        self.enable_voice()
        self.assertTrue(p.evaluate("window.__rec.processLocally"))
        self.assertIn("processLocally", p.evaluate("window.__asked[0]"))
        self.say("use online speech")
        p.wait_for_function("() => window.__rec.processLocally === false && localStorage.getItem('voiceNavLocal') === '0'", timeout=8000)
        self.assert_clean()

    def test_microphone_restarts_at_once_after_a_voice_navigation(self):
        """After a page change the microphone must not wait for the (slow) speech-availability check again."""
        p = self.page
        p.add_init_script("""
            window.SpeechRecognition.available = () => new Promise(r => setTimeout(() => r('available'), 3000));
            Object.defineProperty(window.SpeechRecognition.prototype, 'processLocally', { configurable: true, writable: true, value: false });
        """)
        p.goto(self.url("sales"))
        p.click("#voiceNavBtn")
        p.click("[role=dialog][aria-label='Enable voice control'] button:has-text('Enable')")
        p.wait_for_function("() => window.__rec && window.__rec.started", timeout=8000)   # first time: waits for the check, then remembers
        self.say("go to customers")
        p.wait_for_url("**/customers/**", timeout=8000)
        p.wait_for_function("() => window.__rec && window.__rec.started", timeout=1500)   # well under the 3 s check
        self.assert_clean()

    def test_without_on_device_speech_offline_use_falls_back_to_the_command_box(self):
        p = self.page
        # browser has no on-device recogniser (like Chrome before 139) and the user is working offline
        p.add_init_script("localStorage.setItem('voiceNavLocal', '1');")
        p.goto(self.url("sales"))
        self.enable_voice_without_start()
        p.wait_for_selector("#voiceNavType")
        self.assertFalse(p.evaluate("!!window.__rec && !!window.__rec.started"), "must not start the internet speech service")
        self.assertIn("without the internet", p.inner_text(".voice-nav-status"))

    def test_speech_pack_is_downloaded_in_the_background_while_online(self):
        p = self.page
        p.add_init_script("""
            window.__installed = [];
            window.SpeechRecognition.available = async () => 'downloadable';
            window.SpeechRecognition.install = async (o) => { window.__installed.push(JSON.stringify(o)); return true; };
            Object.defineProperty(window.SpeechRecognition.prototype, 'processLocally', { configurable: true, writable: true, value: false });
        """)
        p.goto(self.url("sales"))
        self.enable_voice()
        p.wait_for_function("() => window.__installed.length === 1")
        self.assertFalse(p.evaluate("window.__rec.processLocally"), "online use stays on the more accurate cloud engine")

    def test_network_error_switches_to_the_on_device_recogniser(self):
        p = self.page
        p.add_init_script("""
            window.SpeechRecognition.available = async () => 'available';
            Object.defineProperty(window.SpeechRecognition.prototype, 'processLocally', { configurable: true, writable: true, value: false });
        """)
        p.goto(self.url("sales"))
        self.enable_voice()
        p.evaluate("window.__rec.onerror({ error: 'network' })")
        p.wait_for_function("() => window.__rec.processLocally === true", timeout=8000)

    def test_command_box_is_dark_in_dark_mode(self):
        p = self.page
        p.goto(self.url("sales"))
        p.evaluate("document.documentElement.classList.add('dark-mode'); document.body.classList.add('dark-mode')")
        p.keyboard.press("Alt+Shift+K")
        p.wait_for_selector("#voiceNavType")
        bg = p.evaluate("getComputedStyle(document.getElementById('voiceNavType')).backgroundColor")
        self.assertEqual(bg, "rgb(23, 32, 51)")
        p.evaluate("document.body.classList.remove('dark-mode')")   # the app may set the class on <html> only
        self.assertEqual(p.evaluate("getComputedStyle(document.getElementById('voiceNavType')).backgroundColor"), "rgb(23, 32, 51)")
        if os.environ.get("DARK_SHOT"):
            p.screenshot(path=os.environ["DARK_SHOT"])

    OFFLINE = {"engine": "/static/vendor/vosk/vosk.js", "worker": "/static/vendor/vosk/vosk-worker.js", "model": "/static/vosk/model.tar.gz"}
    STUB_VOSK = """
        window.Vosk = { createModel: async () => ({ KaldiRecognizer: class {
            constructor(rate) { window.__recog = this; this.rate = rate; this.h = {}; }
            on(e, f) { this.h[e] = f; } acceptWaveform() { window.__fed = (window.__fed || 0) + 1; } remove() { window.__removed = true; }
        } }) };
        navigator.mediaDevices.getUserMedia = async () => new AudioContext().createMediaStreamDestination().stream;
    """

    def test_bundled_offline_engine_drives_voice_control_when_the_browser_has_no_speech_recognition(self):
        from unittest import mock
        p = self.page
        p.add_init_script("delete window.SpeechRecognition; delete window.webkitSpeechRecognition;" + self.STUB_VOSK)
        p.route("**/static/vosk/model.tar.gz", lambda route: route.fulfill(status=200, body=b"stub"))
        with mock.patch("accounts.voice.offline_engine", return_value=self.OFFLINE):
            p.goto(self.url("sales"))
            self.assertEqual(p.inner_text("#voiceNavBtn .voice-nav-label"), "Voice")
            self.enable_voice_without_start()
            p.wait_for_function("() => window.__recog")
            p.wait_for_function("() => document.getElementById('voiceNavBtn').getAttribute('aria-pressed') === 'true'")
            p.wait_for_function("() => window.__fed > 0")          # microphone audio is being fed to the engine
            p.evaluate("window.__recog.h.result({ result: { text: 'go to customers' } })")
            p.wait_for_url(re.compile(r"customers"))
            self.assert_clean()

    def test_offline_preference_uses_the_bundled_engine_when_on_device_speech_is_unavailable(self):
        from unittest import mock
        p = self.page
        p.add_init_script("localStorage.setItem('voiceNavLocal', '1');" + self.STUB_VOSK)   # FakeRec has no on-device mode
        p.route("**/static/vosk/model.tar.gz", lambda route: route.fulfill(status=200, body=b"stub"))
        with mock.patch("accounts.voice.offline_engine", return_value=self.OFFLINE):
            p.goto(self.url("sales"))
            self.enable_voice_without_start()
            p.wait_for_function("() => window.__recog")
            self.assertFalse(p.evaluate("!!window.__rec && !!window.__rec.started"), "the internet speech service must not be used")
            self.assertEqual(p.locator("#voiceNavType").count(), 0)

    def test_real_engine_loads_under_the_enforced_csp_and_reports_a_missing_model_clearly(self):
        from unittest import mock
        p = self.page
        p.add_init_script("delete window.SpeechRecognition; delete window.webkitSpeechRecognition;")
        with mock.patch("accounts.voice.offline_engine", return_value=self.OFFLINE):
            p.goto(self.url("sales"))
            self.enable_voice_without_start()
            p.wait_for_selector("#voiceNavType", timeout=30000)               # model file is absent in the test: clear fallback
            self.assertIn("speech model file not found", p.inner_text(".voice-nav-status"))
            self.assertEqual(p.evaluate("window.__violations"), [], "worker/WebAssembly must be allowed by the CSP")

    def test_real_engine_worker_starts_under_the_enforced_csp(self):
        """Starts the genuine engine (WebAssembly in a worker) against a bogus model: it must get as far as
        loading the model without any CSP violation or eval error; a real model is what makes it recognise."""
        from pathlib import Path
        from unittest import mock

        from django.conf import settings
        bogus = Path(settings.BASE_DIR) / "static" / "vosk" / "_test_bogus.tar.gz"
        bogus.parent.mkdir(parents=True, exist_ok=True)
        existed_dir = bogus.parent
        bogus.write_bytes(b"not a model")
        self.addCleanup(lambda: bogus.unlink(missing_ok=True))
        self.addCleanup(lambda: existed_dir.rmdir() if existed_dir.exists() and not any(existed_dir.iterdir()) else None)
        p = self.page
        p.add_init_script("delete window.SpeechRecognition; delete window.webkitSpeechRecognition;")
        messages = []
        p.on("console", lambda m: messages.append(m.text))
        offline = dict(self.OFFLINE, model="/static/vosk/_test_bogus.tar.gz")
        with mock.patch("accounts.voice.offline_engine", return_value=offline):
            p.goto(self.url("sales"))
            self.enable_voice_without_start()
            p.wait_for_function("() => window.Vosk", timeout=20000)
            p.wait_for_timeout(6000)
        self.assertEqual(p.evaluate("window.__violations"), [])
        self.assertFalse([m for m in messages if "Content Security Policy" in m or "EvalError" in m], messages)

    def test_cart_is_a_drawer_with_a_floating_bar_and_card_badges(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.assertTrue(p.is_hidden("#cartPanel"), "the cart starts out of the way")
        self.assertTrue(p.is_hidden("#viewCartBar"), "nothing to show while the cart is empty")
        card = p.locator(".enterprise-product-card", has_text="Water").first
        card.click()
        card.click()
        p.wait_for_selector("#viewCartBar", state="visible")
        p.wait_for_function("() => document.getElementById('barCount').textContent.trim() === '2'")
        self.assertEqual(p.inner_text("#barCount"), "2")
        self.assertEqual(p.inner_text("#cartTopCount"), "2")
        p.wait_for_function("() => document.querySelector('.in-cart-badge') && document.querySelector('.in-cart-badge').textContent.trim() === '2'")
        self.assertEqual(card.locator(".in-cart-badge").inner_text(), "2")
        self.assertIn("in-cart", card.get_attribute("class"))
        # open from the bar: full-height drawer with the cart and the checkout button
        p.click("#viewCartBar")
        p.wait_for_selector("#cartPanel", state="visible")
        box = p.evaluate("(() => { const r = document.getElementById('cartPanel').getBoundingClientRect(); return [r.top, r.height, innerHeight]; })()")
        self.assertEqual(box[0], 0)
        self.assertGreaterEqual(box[1], box[2] - 1, "the drawer uses the full window height")
        p.keyboard.press("Escape")
        p.wait_for_function("() => document.getElementById('cartPanel').getBoundingClientRect().left >= innerWidth - 1")
        # the backdrop closes it too; the top button toggles it
        p.click("#cartTopBtn")
        p.wait_for_selector("#cartPanel", state="visible")
        p.mouse.click(40, 400)
        p.wait_for_function("() => !document.body.classList.contains('pos-cart-open')")
        # starting checkout hands over to the checkout dialog and puts the drawer away
        p.click("#viewCartBar")
        p.click("#openCheckoutBtn")
        p.wait_for_selector("#checkoutOverlay", state="visible")
        p.wait_for_function("() => !document.body.classList.contains('pos-cart-open')")
        p.click("#closeCheckoutBtn")
        # removing everything clears the badge and hides the bar
        p.click("#viewCartBar")
        p.click("[data-action=removeItem]")
        p.wait_for_function("() => document.getElementById('viewCartBar').hidden === false && document.getElementById('barCount').textContent === '0' || document.getElementById('viewCartBar').hidden")
        self.assertEqual(card.locator(".in-cart-badge").count(), 0)
        self.assert_clean()

    def test_search_bar_stays_pinned_while_scrolling_the_catalogue(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        p.evaluate("(() => { const g = document.getElementById('productGrid'); for (let i = 0; i < 10; i++) g.insertAdjacentHTML('beforeend', g.innerHTML); })()")
        p.mouse.wheel(0, 1500)
        p.wait_for_timeout(400)
        top = p.evaluate("document.querySelector('.pos-sticky-head').getBoundingClientRect().top")
        nav = p.evaluate("document.querySelector('.navbar-pro').getBoundingClientRect().height")
        self.assertAlmostEqual(top, nav, delta=3)

    def test_voice_opens_and_closes_the_cart(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.enable_voice()
        self.say("add water")
        self.wait_cart(1)
        self.say("open the cart")
        p.wait_for_function("() => document.body.classList.contains('pos-cart-open')")
        self.say("close the cart")
        p.wait_for_function("() => !document.body.classList.contains('pos-cart-open')")
        self.assert_clean()

    def test_near_miss_offers_a_suggestion_and_yes_opens_it(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.enable_voice()
        self.say("invent")
        p.wait_for_timeout(500)
        p.wait_for_selector("#voiceNavConfirm", state="attached", timeout=3000)
        self.assertIn("did you mean", p.inner_text("#voiceNavConfirm").lower())
        self.say("cancel")
        p.wait_for_selector("#voiceNavConfirm", state="detached")
        self.assertIn("/sales/", p.url)
        self.assert_clean()

    def test_asking_for_a_figure_reads_it_aloud(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.enable_voice()
        self.say("how many orders today")
        p.wait_for_function("() => window.__spoken.some(t => /orders/i.test(t))")
        self.assert_clean()

    def test_settled_page_command_runs_before_the_final_result(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.enable_voice()
        p.evaluate("() => window.__partial('go to customers')")
        self.assertIn("go to customers", p.inner_text(".voice-nav-status"))   # shown live while speaking
        p.wait_for_url("**" + reverse("customers"), timeout=5000)
        self.assert_clean()

    def test_partial_speech_never_fills_forms_or_runs_till_commands(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.enable_voice()
        p.evaluate("() => window.__partial('clear the cart')")
        p.evaluate("() => window.__partial('open the cart')")      # a safe command: settles then runs
        p.wait_for_function("() => document.body.classList.contains('pos-cart-open')", timeout=5000)
        p.evaluate("() => window.__partial('add two')")
        p.wait_for_timeout(900)
        self.assertEqual(p.locator("#cartItems .cart-item").count(), 0)
        self.assert_clean()

    def test_exact_product_name_adds_early_but_a_name_that_could_grow_waits(self):
        """"add milk" runs from the settled partial only when no other product name starts with "milk"."""
        make_product(self.business, "Zebra Biscuit", stock=20, price="3.00")
        make_product(self.business, "Cola", stock=20, price="2.00")
        make_product(self.business, "Cola Zero", stock=20, price="2.00")
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.enable_voice()
        p.evaluate("() => window.__partial('add cola')")                 # "cola zero" exists: must keep waiting
        p.wait_for_timeout(1400)
        self.assertEqual(p.locator("#cartItems .cart-item").count(), 0)
        p.evaluate("() => window.__partial('add zebra biscuit')")        # unambiguous: runs without the final result
        self.wait_cart(1)
        self.assertIn("Zebra Biscuit", p.inner_text("#cartItems"))
        self.say("add zebra biscuit")                                    # the final result must not add it a second time
        p.wait_for_timeout(600)
        self.assertEqual(p.locator("#cartItems .cart-item").count(), 1)
        self.assertIn("1", p.inner_text("#cartItems .cart-item"))
        self.assert_clean()

    def test_two_factor_pages_render_under_the_enforced_policy(self):
        p = self.page
        p.goto(self.url("two_factor"))
        p.wait_for_selector(".qr svg")
        box = p.eval_on_selector(".qr svg", "e => { const r = e.getBoundingClientRect(); return [r.width, r.height]; }")
        self.assertGreater(box[0], 100)
        self.assertIn(" ", p.inner_text(".key").strip())               # the key is shown in groups of four
        self.assert_clean()
        p.set_viewport_size({"width": 360, "height": 740})
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 361)

    def test_dashboard_charts_draw_todays_sale(self):
        from decimal import Decimal
        from sales.models import Sale, SaleItem
        product = Inventory.objects.get(business=self.business, product_name="Blue Soap")
        sale = Sale.objects.create(business=self.business, staff=self.user, status="Completed", payment_method="Cash",
                                   subtotal=Decimal("9.00"), total=Decimal("9.00"), amount_paid=Decimal("10.00"))
        SaleItem.objects.create(sale=sale, product=product, quantity=2, price=Decimal("4.50"), cost_price=Decimal("2.00"))
        p = self.page
        p.goto(self.url("index"))
        p.wait_for_function("() => ['salesChart','topProductsChart','profitChart'].every(id => window.Chart && Chart.getChart(id))", timeout=8000)
        last = p.evaluate("() => { const d = Chart.getChart('salesChart').data.datasets[0].data; return d[d.length - 1]; }")
        self.assertEqual(last, 9.0)
        self.assertEqual(p.evaluate("() => Chart.getChart('topProductsChart').data.labels"), ["Blue Soap"])
        self.assertEqual(p.evaluate("() => { const c = Chart.getChart('profitChart').data.datasets; return c[0].data.slice(-1)[0]; }"), 9.0)
        p.wait_for_function("() => document.getElementById('revenue').textContent.replace('GH¢', '').trim() === '9.00'", timeout=8000)    # the cards load separately from the charts
        self.assertEqual(p.inner_text("#revenue").replace("GH¢", "").strip(), "9.00")
        self.assert_clean()

    def test_sale_details_drawer_scrolls_when_a_sale_has_many_lines(self):
        from decimal import Decimal
        from sales.models import Sale, SaleItem
        sale = Sale.objects.create(business=self.business, staff=self.user, status="Completed", payment_method="Cash",
                                   receipt_number="R-SCROLL", subtotal=Decimal("400"), total=Decimal("400"), amount_paid=Decimal("400"))
        for i in range(40):
            product = Inventory.objects.create(business=self.business, product_name=f"Long list item {i}", stock_quantity=5,
                                               cost_price=Decimal("1.00"), selling_price=Decimal("10.00"))
            SaleItem.objects.create(sale=sale, product=product, quantity=1, price=Decimal("10.00"), cost_price=Decimal("1.00"))
        p = self.page
        p.set_viewport_size({"width": 1280, "height": 600})
        p.goto(self.url("view_sales"))
        p.locator("tr.sh-row", has_text="R-SCROLL").first.click()
        p.wait_for_selector("#saleDrawerBody .sd-header", timeout=8000)
        p.wait_for_timeout(500)                                   # the slide-in animation
        info = p.evaluate("""() => { const b = document.getElementById('saleDrawerBody'), d = document.getElementById('saleDrawer');
            return {tall: b.scrollHeight > b.clientHeight, drawer: d.getBoundingClientRect().height, win: innerHeight,
                    overflow: getComputedStyle(b).overflowY}; }""")
        self.assertTrue(info["tall"], info)
        self.assertLessEqual(info["drawer"], info["win"] + 1)
        self.assertEqual(info["overflow"], "auto")
        p.evaluate("() => { document.getElementById('saleDrawerBody').scrollTop = 100000; }")
        self.assertGreater(p.evaluate("() => document.getElementById('saleDrawerBody').scrollTop"), 100)
        self.assert_clean()

    def test_every_field_button_and_image_has_a_name_for_screen_readers(self):
        """Fields have a label, icon-only buttons say what they do, pictures have an alt attribute."""
        p = self.page
        problems = {}
        pages = ("index", "sales", "view_sales", "customers", "view_inventory", "inventory", "expiry_dashboard", "purchase_list",
                 "category_list", "business_profile", "staff_list", "stocktake_list", "till_close", "sales_summary", "product_aliases")
        for name in pages:
            p.goto(self.url(name))
            p.wait_for_load_state("networkidle")
            p.wait_for_timeout(400)                                # the names are filled in just after the page loads
            found = p.evaluate("""() => {
                const bad = [];
                document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]), select, textarea').forEach(e => {
                    if (!e.getClientRects().length || e.getAttribute('aria-label') || e.getAttribute('aria-labelledby') || e.title || (e.labels && e.labels.length)) return;
                    bad.push('field ' + (e.id || e.name));
                });
                document.querySelectorAll('button').forEach(b => {
                    if (b.textContent.trim() || b.getAttribute('aria-label') || b.title || b.getAttribute('aria-labelledby')) return;
                    if (b.querySelector('i[class*=fa-]')) bad.push('button ' + (b.id || b.className));
                });
                document.querySelectorAll('img:not([alt])').forEach(i => bad.push('img ' + i.getAttribute('src')));
                return bad;
            }""")
            if found:
                problems[name] = found
        self.assertEqual(problems, {})

    def test_stock_cards_open_a_usable_window_not_a_blurred_page(self):
        Inventory.objects.filter(product_name="Water").update(stock_quantity=0)
        Inventory.objects.filter(product_name="Blue Soap").update(stock_quantity=3)
        make_product(self.business, "Candle", stock=1, price="2.00")
        p = self.page
        p.goto(self.url("index"))
        p.wait_for_load_state("networkidle")
        for _ in range(2):                                           # opening twice must not stack a second backdrop
            p.click("button[data-args='[\"low\"]']")
            p.wait_for_selector("#stockModalBody .db-stock-modal-row", timeout=8000)
            p.wait_for_timeout(400)
            info = p.evaluate("""() => { const m = document.getElementById('stockModal'), dlg = m.querySelector('.modal-content').getBoundingClientRect();
                const top = document.elementFromPoint(dlg.x + dlg.width / 2, dlg.y + 30);
                return {inside: !!(top && m.contains(top)), z: +getComputedStyle(m).zIndex, backdrops: document.querySelectorAll('.modal-backdrop').length,
                        title: document.getElementById('stockModalTitle').textContent,
                        names: [...document.querySelectorAll('.db-sm-name')].map(e => e.textContent), pills: [...document.querySelectorAll('.db-sm-qty')].map(e => e.textContent)}; }""")
            self.assertTrue(info["inside"], info)                    # the window, not the dim layer, is what the user clicks
            self.assertGreater(info["z"], 1049)
            self.assertEqual(info["backdrops"], 1)
            self.assertEqual(info["title"], "Products running low")
            self.assertEqual(info["names"], ["Candle", "Blue Soap"])          # fewest first
            self.assertEqual(info["pills"], ["1 left", "3 left"])
            p.locator("#stockSearch").press_sequentially("blue")
            self.assertEqual(p.locator(".db-sm-name").count(), 1)
            p.click("#stockModal .btn-close")
            p.wait_for_selector(".modal-backdrop", state="detached", timeout=5000)
            self.assertFalse(p.evaluate("() => document.body.classList.contains('modal-open')"))
        p.click("button[data-args='[\"out\"]']")
        p.wait_for_selector("#stockModalBody .db-sm-qty.is-out", timeout=8000)
        self.assertEqual(p.inner_text(".db-sm-name"), "Water")
        self.assertEqual(p.inner_text("#stockModalTitle"), "Products out of stock")
        self.assert_clean()

    def test_the_real_login_form_signs_you_in(self):
        p = self.page
        p.context.clear_cookies()
        p.goto(self.live_server_url + "/")
        self.assertTrue(p.is_visible("form input[type=password]"))
        self._login(via_form=True)
        self.assertNotEqual(p.url.rstrip("/"), self.live_server_url)

    def test_stock_window_says_so_when_the_list_cannot_load(self):
        p = self.page
        p.goto(self.url("index"))
        p.wait_for_load_state("networkidle")
        p.route("**/api/inventory-modal/**", lambda route: route.fulfill(status=500, body="boom"))
        p.click("button[data-args='[\"low\"]']")
        p.wait_for_selector("#stockModalBody .text-danger", timeout=8000)
        self.assertIn("HTTP 500", p.inner_text("#stockModalBody"))

    def test_a_dashboard_widget_that_cannot_load_says_so(self):
        p = self.page
        p.route("**/api/sales-chart/**", lambda route: route.fulfill(status=500, body="boom"))
        p.route("**/api/ai-insights/**", lambda route: route.abort())
        p.goto(self.url("index"))
        p.wait_for_selector("#salesChart ~ .db-load-failed, .db-card-body.chart .db-load-failed", timeout=8000)
        self.assertIn("HTTP 500", p.inner_text(".db-card-body.chart .db-load-failed"))
        p.wait_for_selector("#insightsList .db-load-failed", timeout=8000)
        self.assertEqual(p.locator("#topProductsChart").is_visible(), True)       # the other widgets are unaffected

    @override_settings(SESSION_IDLE_TIMEOUT_MINUTES=0.1)          # 6 s idle limit, warning from 3 s
    def test_idle_warning_appears_and_staying_signed_in_works(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector("#sessionGuard.is-open", timeout=8000)
        self.assertIn("signed out in", p.inner_text("#sessionGuard"))
        self.assertTrue(p.evaluate("() => document.activeElement && document.activeElement.id === 'sessionGuardStay'"))
        p.click("#sessionGuardStay")
        p.wait_for_selector("#sessionGuard:not(.is-open)", state="attached", timeout=3000)
        self.assertIn("/sales", p.url)                                 # still here, not sent to the sign-in page

    @override_settings(SESSION_IDLE_TIMEOUT_MINUTES=0.1)
    def test_working_on_the_page_keeps_the_warning_away(self):
        p = self.page
        p.goto(self.url("sales"))
        for _ in range(9):                                             # ~7 s of activity, longer than the whole limit
            p.mouse.move(100 + _ * 10, 200)
            p.wait_for_timeout(800)
        self.assertEqual(p.locator("#sessionGuard.is-open").count(), 0)
        self.assertIn("/sales", p.url)

    @override_settings(SESSION_IDLE_TIMEOUT_MINUTES=0.1)
    def test_doing_nothing_signs_out(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_url(lambda url: "next=" in url, timeout=15000)
        self.assertIn("next=", p.url)

    def test_stock_take_count_page_works_with_keyboard_and_scanner(self):
        from decimal import Decimal

        from inventory.models import StockTake, StockTakeLine
        soap = Inventory.objects.get(business=self.business, product_name="Blue Soap")
        other = Inventory.objects.create(business=self.business, product_name="Green Tea", stock_quantity=12,
                                         cost_price=Decimal("1.00"), selling_price=Decimal("2.00"), barcode="999111")
        take = StockTake.objects.create(business=self.business, reference="ST-TEST-001", created_by=self.user)
        for p_ in (soap, other):
            StockTakeLine.objects.create(stock_take=take, product=p_, expected=p_.stock_quantity, unit_cost=p_.cost_price)
        p = self.page
        p.goto(self.live_server_url + reverse("stocktake_count", args=[take.pk]))
        p.fill("#stSearch", "999111")                                     # a scanner types the code and presses Enter
        self.assertEqual(p.locator("#stTable tbody tr:visible").count(), 1)
        p.press("#stSearch", "Enter")
        self.assertTrue(p.evaluate("() => document.activeElement.classList.contains('st-input')"))
        p.keyboard.type("10")
        self.assertEqual(p.inner_text("#stTable tbody tr:visible .st-diff"), "-2")
        self.assertEqual(p.inner_text("#stCounted"), "1")
        p.fill("#stSearch", "")
        p.check("#stOnlyUncounted")
        self.assertEqual(p.locator("#stTable tbody tr:visible").count(), 1)       # the counted one is hidden
        p.click("button[value=review]")
        p.wait_for_url("**/review/")
        self.assertIn("Green Tea", p.inner_text("main, body"))
        p.click("text=Apply these changes")
        p.wait_for_selector("text=Completed")
        self.assertEqual(Inventory.objects.get(pk=other.pk).stock_quantity, 10)
        self.assert_clean()

    def test_app_never_acts_on_its_own_voice(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.enable_voice()
        p.click("#voiceNavSpeakBtn")                        # spoken replies on
        p.wait_for_timeout(1500)
        self.say("blorp zzz qqq")                           # not a command
        p.wait_for_timeout(300)
        spoken = p.evaluate("window.__spoken")
        self.assertFalse([t for t in spoken if "catch" in t.lower()], "error prompts must never be spoken")
        # the speaker's own words coming back through the microphone are ignored
        p.evaluate("() => window.__spoken.push('x')")
        p.evaluate("() => window.__rec.onresult({resultIndex:0, results:[Object.assign([{transcript:'spoken replies on'}],{isFinal:true})]})")
        self.say("repeat that")
        p.wait_for_timeout(1500)
        before = p.evaluate("window.__spoken.length")
        self.say("spoken replies on and the voice is ready")
        p.wait_for_timeout(300)
        self.assertEqual(p.evaluate("window.__spoken.length"), before)
        self.assert_clean()

    def test_next_command_is_not_swallowed_after_an_early_run_and_an_engine_restart(self):
        """A settled partial runs early; the engine then restarts and numbers results from 0 again. The next command
        must still run the first time (it used to be dropped, so people had to say it twice)."""
        p = self.page
        p.goto(self.url("customers"))
        p.wait_for_load_state("networkidle")
        self.enable_voice()
        p.evaluate("() => window.__partial('show the command box')")
        p.wait_for_selector("#voiceNavType", timeout=5000)             # ran early, from the partial
        p.evaluate("() => document.getElementById('voiceNavType').remove()")
        p.evaluate("() => window.__rec.onend()")                        # the engine session ends; the app restarts it
        p.wait_for_timeout(450)
        self.say("show the command box")                                # first result of the new session
        p.wait_for_selector("#voiceNavType", timeout=3000)
        self.assert_clean()

    def test_stop_is_heard_while_the_app_is_speaking_and_the_next_command_follows_quickly(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.enable_voice()
        p.click("#voiceNavSpeakBtn")                                    # spoken replies on
        p.wait_for_timeout(1200)
        p.evaluate("() => { window.__holdSpeech = true; }")             # the page description never finishes by itself
        self.say("what is this page")
        p.wait_for_function("() => window.__spoken.length > 1", timeout=4000)
        self.say("open the cart")                                       # ignored: it could be our own voice
        p.wait_for_timeout(300)
        self.assertFalse(p.evaluate("document.body.classList.contains('pos-cart-open')"))
        p.evaluate("() => { window.__holdSpeech = false; }")            # (the short "Stopped reading" reply may finish)
        self.say("stop reading")                                        # but "stop" always works
        p.wait_for_function("() => (document.querySelector('.voice-nav-status')||{}).textContent.includes('Stopped')", timeout=3000)
        p.wait_for_timeout(450)                                         # only a short tail, not a long silence
        self.say("open the cart")
        try:
            p.wait_for_function("() => document.body.classList.contains('pos-cart-open')", timeout=3000)
        except Exception:  # noqa: BLE001
            self.fail("cart did not open; %r" % p.evaluate("[(document.querySelector('.voice-nav-status')||{}).textContent, document.body.className, window.__spoken.slice(-3)]"))
        self.assert_clean()

    def test_app_is_not_deaf_if_the_browser_never_reports_that_speech_finished(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.enable_voice()
        p.click("#voiceNavSpeakBtn")
        p.wait_for_timeout(1200)
        p.evaluate("() => { window.__holdSpeech = true; }")             # "finished speaking" never arrives
        self.say("spoken replies on")
        p.wait_for_function("() => window.__spoken.length > 1", timeout=3000)
        p.wait_for_timeout(3800)                                        # the reply is short: the deadline passes
        self.say("open the cart")
        p.wait_for_function("() => document.body.classList.contains('pos-cart-open')", timeout=3000)
        self.assert_clean()

    def test_natural_phrasing_adds_several_items_at_once(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.enable_voice()
        self.say("give me two blue soap and three water")
        self.wait_cart(2)
        qtys = sorted(t.strip() for t in p.locator(".qty-value").all_text_contents())
        self.assertEqual(qtys, ["2", "3"])
        self.say("one more water")
        p.wait_for_function("() => [...document.querySelectorAll('.qty-value')].some(e => e.textContent.trim() === '4')")
        self.assert_clean()

    def test_change_quantity_of_a_line_by_voice(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.enable_voice()
        self.say("add water")
        self.wait_cart(1)
        self.say("change water to five")
        p.wait_for_function("() => [...document.querySelectorAll('.qty-value')].some(e => e.textContent.trim() === '5')")
        self.say("make it two")
        p.wait_for_function("() => [...document.querySelectorAll('.qty-value')].some(e => e.textContent.trim() === '2')")
        self.say("set water to 99")                      # only 20 in stock
        p.wait_for_function("() => [...document.querySelectorAll('.qty-value')].some(e => e.textContent.trim() === '20')")
        self.say("set water to zero")                    # never deletes silently
        p.wait_for_timeout(400)
        self.assertEqual(p.locator("#cartItems .cart-item").count(), 1)
        self.assert_clean()

    def test_undo_brings_back_a_removed_item(self):
        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        self.enable_voice()
        self.say("undo")                                  # nothing to undo yet: no harm
        p.wait_for_timeout(300)
        self.say("add water")
        self.wait_cart(1)
        self.say("remove water")
        p.wait_for_function("() => document.querySelectorAll('#cartItems .cart-item').length === 0")
        self.say("undo")
        self.wait_cart(1)
        self.assert_clean()

    def test_sort_a_list_by_voice(self):
        p = self.page
        make_product(self.business, "Cheap Thing", stock=5, price="1.50")
        make_product(self.business, "Dear Thing", stock=5, price="99.00")
        p.goto(self.url("view_inventory"))
        p.wait_for_selector("table tbody tr")
        self.enable_voice()

        def firsts():
            return p.evaluate("() => [...document.querySelectorAll('table tbody tr')].map(r => r.cells[3] ? r.cells[3].innerText : '')")

        self.say("sort by selling price highest first")
        p.wait_for_function("() => /Sorted by Selling Price/.test(document.querySelector('.voice-nav-status').textContent)")
        prices = [float(x.replace('GH¢', '').replace(',', '').strip()) for x in firsts() if x.strip()]
        self.assertEqual(prices, sorted(prices, reverse=True))
        self.say("sort by price")                           # two price columns: it asks which one, changes nothing
        p.wait_for_function("() => /Which column/.test(document.querySelector('.voice-nav-status').textContent)")
        self.say("sort by selling price")                   # no direction: first time ascending
        p.wait_for_function("() => /lowest first/.test(document.querySelector('.voice-nav-status').textContent)")
        prices = [float(x.replace('GH¢', '').replace(',', '').strip()) for x in firsts() if x.strip()]
        self.assertEqual(prices, sorted(prices))
        self.assert_clean()

    def test_show_only_low_stock_uses_the_status_badges(self):
        p = self.page
        make_product(self.business, "Nearly Gone", stock=1, price="2.00")
        low = Inventory.objects.get(business=self.business, product_name="Nearly Gone")
        low.minimum_stock = 3
        low.save()
        p.goto(self.url("view_inventory"))
        p.wait_for_selector("table tbody tr")
        self.enable_voice()
        self.say("show only low stock")
        p.wait_for_function("() => /marked/.test(document.querySelector('.voice-nav-status').textContent)")
        shown = p.evaluate("() => [...document.querySelectorAll('table tbody tr')].filter(r => r.style.display !== 'none').map(r => r.innerText)")
        self.assertEqual(len(shown), 1)
        self.assertIn("Nearly Gone", shown[0])
        self.say("clear filter")
        p.wait_for_function("() => [...document.querySelectorAll('table tbody tr')].every(r => r.style.display !== 'none')")
        self.assert_clean()

    def test_collapsing_the_menu_widens_every_kind_of_page(self):
        p = self.page
        for name in ("sales", "view_sales"):
            p.goto(self.url(name))
            p.wait_for_load_state("domcontentloaded")
            main = "body > .wrapper > div:not(.main-sidebar):not(.navbar-pro):not(.sidebar-overlay):not(.main-footer):not(#sidebarOverlay)"
            left = lambda: p.evaluate("sel => document.querySelector(sel).getBoundingClientRect().left", main)
            self.assertGreater(left(), 250)
            p.click("#sidebarToggle")
            p.wait_for_timeout(500)
            self.assertLess(left(), 100, "content must follow the collapsed menu on " + name)
            if os.environ.get("COLLAPSE_SHOT"):
                p.screenshot(path=os.environ["COLLAPSE_SHOT"] + name + ".png")
            self.assertLess(p.evaluate("document.querySelector('.main-sidebar').getBoundingClientRect().width"), 100)
            # remembered on the next page
            p.goto(self.url("sales"))
            self.assertIn("sidebar-collapse", p.get_attribute("body", "class"))
            p.click("#sidebarToggle")
            p.wait_for_timeout(300)
            self.assertGreater(left(), 250)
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
        p.wait_for_selector("#cartItems .cart-item", state="attached")
        self.assertEqual(p.locator("#cartItems .cart-item").count(), 1)
        p.click("#viewCartBar")                       # the cart is a drawer now
        p.wait_for_selector("#cartPanel", state="visible")
        # quantity buttons use delegated data-action handlers (no inline JS)
        p.locator("[data-action=increaseQty]").first.click()
        self.assertEqual(p.locator(".qty-value").first.inner_text().strip(), "2")
        p.locator("[data-action=decreaseQty]").first.click()
        self.assertEqual(p.locator(".qty-value").first.inner_text().strip(), "1")
        p.keyboard.press("Escape")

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

    def test_till_keeps_selling_offline_and_sends_the_sale_when_back_online(self):
        from sales.models import Sale

        p = self.page
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        p.evaluate("navigator.serviceWorker.ready.then(() => true)")
        for _ in range(40):                                      # polled with evaluate(): wait_for_function is blocked by the page's CSP
            if p.evaluate("navigator.serviceWorker.controller !== null"):
                break
            p.wait_for_timeout(500)
        p.reload()                                    # now the till page and its files are kept on the device
        p.wait_for_selector(".enterprise-product-card")
        self.context.set_offline(True)
        p.reload()
        p.wait_for_selector(".enterprise-product-card")
        p.locator(".enterprise-product-card", has_text="Water").first.click()
        p.wait_for_selector("#cartItems .cart-item")
        p.click("#viewCartBar")
        p.click("#openCheckoutBtn")
        p.wait_for_selector("#checkoutOverlay")
        p.evaluate("""() => { document.querySelector('#id_payment_method').value = 'Cash';
                              const a = document.querySelector('[name=amount_paid]'); if (a) a.value = '50'; }""")
        p.click("#completeSaleBtn")
        p.wait_for_selector("#offlineBar", state="visible")
        queued = p.evaluate("JSON.parse(localStorage.getItem('posOfflineQueue:%d') || '[]').length" % self.business.pk)
        self.assertEqual(queued, 1)
        self.assertEqual(Sale.objects.count(), 0)
        self.context.set_offline(False)
        for _ in range(60):
            if Sale.objects.filter(business=self.business).count():
                break
            p.wait_for_timeout(500)
        self.assertEqual(Sale.objects.filter(business=self.business).count(), 1)
        for _ in range(20):
            if p.evaluate("JSON.parse(localStorage.getItem('posOfflineQueue:%d') || '[]').length === 0" % self.business.pk):
                break
            p.wait_for_timeout(500)
        self.assertTrue(p.evaluate("JSON.parse(localStorage.getItem('posOfflineQueue:%d') || '[]').length === 0" % self.business.pk))
        self.assert_clean()

    # -- page language ---------------------------------------------------------
    def test_page_language_translates_text_and_follows_the_switcher(self):
        import json
        import pathlib
        import tempfile
        p = self.page
        with tempfile.TemporaryDirectory() as tmp, self.settings(TRANSLATIONS_DIR=tmp):
            pathlib.Path(tmp, "fr.json").write_text(json.dumps({
                "Total Sales": "Ventes totales",
                "Showing {0} to {1} of {2} entries": "Affichage de {0} à {1} sur {2} entrées",
                "Search products": "Rechercher des produits",
                "Save changes": "Enregistrer",
            }), encoding="utf-8")
            self.context.add_cookies([{"name": "ui_lang", "value": "fr", "url": self.live_server_url}])
            p.goto(self.url("sales"))
            p.wait_for_load_state("domcontentloaded")
            self.assertEqual(p.evaluate("document.documentElement.lang"), "fr")
            # Content the page adds later is translated too (tables, modals, messages).
            p.evaluate("""() => {
                const box = document.createElement('div'); box.id = 'lang-box';
                box.innerHTML = '<p id="a"> Total Sales </p><p id="b">Showing 1 to 2 of 3 entries</p>' +
                    '<input id="c" placeholder="Search products"><input id="d" type="submit" value="Save changes">' +
                    '<p id="e" class="notranslate">Total Sales</p><p id="f">Not in the catalog</p>';
                document.body.appendChild(box);
            }""")
            p.wait_for_function("() => document.getElementById('a').textContent.trim() === 'Ventes totales'")
            self.assertEqual(p.inner_text("#b"), "Affichage de 1 à 2 sur 3 entrées")
            self.assertEqual(p.get_attribute("#c", "placeholder"), "Rechercher des produits")
            self.assertEqual(p.input_value("#d"), "Enregistrer")
            self.assertEqual(p.inner_text("#e"), "Total Sales")          # marked notranslate
            self.assertEqual(p.inner_text("#f"), "Not in the catalog")   # no translation: stays English
            self.assertEqual(p.evaluate("window.uiT('Total Sales')"), "Ventes totales")
            # Choosing another language from the top bar remembers it and reloads in that language.
            p.click("#langToggle")
            p.click("[data-ui-lang=ar]")
            p.wait_for_function("() => document.documentElement.dir === 'rtl'")
            self.assertEqual(p.evaluate("document.documentElement.lang"), "ar")
            self.assertEqual(p.evaluate("window.__violations"), [])
        self.assertEqual(self.errors, [])

    def test_language_can_be_picked_on_the_login_page(self):
        p = self.page
        p.context.clear_cookies()
        p.goto(self.live_server_url + "/")
        p.select_option("#uiLangFloat", "ar")
        p.wait_for_function("() => document.documentElement.dir === 'rtl'")
        self.assertEqual(p.evaluate("document.cookie.includes('ui_lang=ar')"), True)

    def test_receipt_language_picker_changes_the_receipt_and_never_prints(self):
        from sales.models import Sale
        self.page.goto(self.url("sales"))
        soap = Inventory.objects.filter(business=self.business).first()
        self.page.evaluate("""async ([pid, token]) => {
            const body = new URLSearchParams({payment_method: 'Cash', amount_paid: '100', sale_type: 'Completed', product_id: pid, quantity: '1'});
            await fetch(location.href, {method: 'POST', headers: {'X-CSRFToken': token}, body});
        }""", [str(soap.pk), self.page.evaluate("document.querySelector('[name=csrfmiddlewaretoken]').value")])
        sale = Sale.objects.filter(business=self.business).latest("id")
        p = self.page
        p.goto(self.live_server_url + reverse("pos_receipt", args=[sale.pk]))
        self.assertEqual(p.evaluate("document.documentElement.lang"), "en")
        p.select_option("#docLangFloat", "fr")
        p.wait_for_function("() => document.documentElement.lang === 'fr'")
        self.assertIn("lang=fr", p.url)
        self.assertEqual(p.evaluate("document.cookie.includes('ui_lang=')"), False)   # the screen language was not changed
        p.emulate_media(media="print")
        self.assertEqual(p.evaluate("getComputedStyle(document.querySelector('.ui-lang-float')).display"), "none")

    def test_refund_window_shows_totals_steps_quantities_and_refunds(self):
        from sales.models import Sale, SaleItem
        soap = Inventory.objects.get(business=self.business, product_name="Blue Soap")
        p = self.page
        p.goto(self.url("sales"))
        token = p.evaluate("document.querySelector('[name=csrfmiddlewaretoken]').value")
        p.evaluate("""async ([pid, token]) => {
            const body = new URLSearchParams({payment_method: 'Cash', amount_paid: '100', sale_type: 'Completed', product_id: pid, quantity: '3'});
            await fetch(location.href, {method: 'POST', headers: {'X-CSRFToken': token}, body});
        }""", [str(soap.pk), token])
        sale = Sale.objects.filter(business=self.business).latest("id")
        stock_after_sale = Inventory.objects.get(pk=soap.pk).stock_quantity
        p.goto(self.url("view_sales"))
        p.click(f".refund-trigger[data-id='{sale.pk}']")
        p.wait_for_selector("#refundModal .rf-item", state="visible")
        self.assertEqual(p.inner_text("#refundAmount"), "GH\u00a24.50")                       # 1 unit pre-selected
        p.click("#refundModal .rf-step[data-dir='1']")
        p.click("#refundModal .rf-step[data-dir='1']")
        p.click("#refundModal .rf-step[data-dir='1']")                                        # cannot go past what was bought
        self.assertEqual(p.input_value(f"input[name='qty_{SaleItem.objects.get(sale=sale).pk}']"), "3")
        self.assertEqual(p.inner_text("#refundAmount"), "GH\u00a213.50")
        p.click("#refundToggleAll")                                                           # select none
        self.assertTrue(p.is_disabled("#refundConfirm"))
        self.assertEqual(p.inner_text("#refundCount"), "No items selected")
        p.click("#refundToggleAll")
        p.click("#refundModal .rf-chip:has-text('Damaged item')")
        self.assertEqual(p.input_value("#refundReason"), "Damaged item")
        p.click("#refundModal .rf-step[data-dir='-1']")                                       # refund 2 of 3
        self.assertEqual(p.inner_text("#refundAmount"), "GH\u00a29.00")
        p.click("#refundConfirm")
        p.wait_for_load_state("networkidle")
        self.assertEqual(Inventory.objects.get(pk=soap.pk).stock_quantity, stock_after_sale + 2)
        self.assertEqual(SaleItem.objects.get(sale=sale).refunded_quantity, 2)
        self.assertEqual(self.errors, [])

    def test_refund_window_keeps_floating_buttons_off_the_confirm_button_on_a_phone(self):
        from sales.models import Sale
        soap = Inventory.objects.get(business=self.business, product_name="Blue Soap")
        p = self.page
        p.goto(self.url("sales"))
        token = p.evaluate("document.querySelector('[name=csrfmiddlewaretoken]').value")
        p.evaluate("""async ([pid, token]) => {
            const body = new URLSearchParams({payment_method: 'Cash', amount_paid: '100', sale_type: 'Completed', product_id: pid, quantity: '1'});
            await fetch(location.href, {method: 'POST', headers: {'X-CSRFToken': token}, body});
        }""", [str(soap.pk), token])
        sale = Sale.objects.filter(business=self.business).latest("id")
        p.set_viewport_size({"width": 390, "height": 800})
        p.goto(self.url("view_sales"))
        p.click(f".refund-trigger[data-id='{sale.pk}']")
        p.wait_for_selector("#refundModal .rf-item", state="visible")
        p.wait_for_timeout(500)
        self.assertEqual(p.evaluate("getComputedStyle(document.querySelector('.voice-nav-btn')).display"), "none")
        box = p.locator("#refundConfirm").bounding_box()
        self.assertTrue(p.evaluate("([x, y]) => document.elementFromPoint(x, y).closest('#refundConfirm') !== null",
                                   [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2]))
        self.assertEqual(p.evaluate("document.documentElement.scrollWidth <= 390"), True)

    def test_refund_window_scrolls_on_a_phone_with_a_visible_draggable_bar(self):
        from sales.models import Sale
        soap = Inventory.objects.get(business=self.business, product_name="Blue Soap")
        water = Inventory.objects.get(business=self.business, product_name="Water")
        p = self.page
        p.goto(self.url("sales"))
        token = p.evaluate("document.querySelector('[name=csrfmiddlewaretoken]').value")
        p.evaluate("""async ([a, b, token]) => {
            const body = new URLSearchParams({payment_method: 'Cash', amount_paid: '100', sale_type: 'Completed'});
            body.append('product_id', a); body.append('quantity', '3'); body.append('product_id', b); body.append('quantity', '2');
            await fetch(location.href, {method: 'POST', headers: {'X-CSRFToken': token}, body});
        }""", [str(soap.pk), str(water.pk), token])
        sale = Sale.objects.filter(business=self.business).latest("id")
        p.set_viewport_size({"width": 360, "height": 520})                      # a small, short phone
        p.goto(self.url("view_sales"))
        p.add_style_tag(content="html { scrollbar-width: none; }")              # phones float their page scroll bar over the content
        p.click(f".refund-trigger[data-id='{sale.pk}']")
        p.wait_for_selector("#refundModal .rf-item", state="visible")
        p.wait_for_function("() => document.getElementById('refundTrack').classList.contains('on')")
        # the window fills the phone exactly: nothing is pushed off the side (a 10px margin used to clip the right edge)
        self.assertEqual(p.evaluate("(() => { const r = document.querySelector('#refundModal .modal-content').getBoundingClientRect(); return [Math.round(r.left), Math.round(r.right)] })()"), [0, 360])
        self.assertEqual(p.evaluate("(() => { const b = document.getElementById('refundBody'); return b.scrollHeight > b.clientHeight + 20 })()"), True)
        self.assertTrue(p.is_visible("#refundThumb"))
        self.assertTrue(p.is_visible("#refundMore"))                             # "Scroll for more" while there is more below
        # the confirm button is always on screen, whatever the scroll position
        self.assertTrue(p.evaluate("(() => { const r = document.getElementById('refundConfirm').getBoundingClientRect(); return r.bottom <= innerHeight && r.top >= 0 })()"))
        # dragging the bar scrolls the content to the end
        box = p.locator("#refundThumb").bounding_box()
        track = p.locator("#refundTrack").bounding_box()
        p.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        p.mouse.down()
        p.mouse.move(box["x"] + box["width"] / 2, track["y"] + track["height"] + 40, steps=8)
        p.mouse.up()
        at_end = p.evaluate("(() => { const b = document.getElementById('refundBody'); return b.scrollTop >= b.scrollHeight - b.clientHeight - 2 })()")
        self.assertTrue(at_end)
        self.assertFalse(p.is_visible("#refundMore"))                            # nothing more below
        self.assertTrue(p.is_visible(".rf-note"))                                # the last block can be reached
        top_after = p.evaluate("parseFloat(document.getElementById('refundThumb').style.top)")
        self.assertGreater(top_after, 10)                                        # the thumb moved down with the content
        self.assertEqual(self.errors, [])

    def test_sale_details_drawer_can_be_closed_by_button_outside_click_and_escape(self):
        soap = Inventory.objects.get(business=self.business, product_name="Blue Soap")
        p = self.page
        p.goto(self.url("sales"))
        token = p.evaluate("document.querySelector('[name=csrfmiddlewaretoken]').value")
        p.evaluate("""async ([pid, token]) => {
            const body = new URLSearchParams({payment_method: 'Cash', amount_paid: '100', sale_type: 'Completed', product_id: pid, quantity: '1'});
            await fetch(location.href, {method: 'POST', headers: {'X-CSRFToken': token}, body});
        }""", [str(soap.pk), token])
        shown = "() => document.getElementById('saleDrawer').classList.contains('show')"
        hidden = "() => !document.getElementById('saleDrawer').classList.contains('show') && !document.querySelector('.offcanvas-backdrop')"
        for size in ({"width": 1366, "height": 800}, {"width": 390, "height": 700}):
            p.set_viewport_size(size)
            p.goto(self.url("view_sales"))
            p.add_style_tag(content="html { scrollbar-width: none; }")
            # 1. the close button is on top (not hidden under the top bar) and works
            p.click(".sh-row td:nth-child(2)")
            p.wait_for_function(shown)
            p.wait_for_timeout(500)
            box = p.locator("#saleDrawer .sd-close").bounding_box()
            self.assertTrue(p.evaluate("([x, y]) => document.elementFromPoint(x, y).closest('.sd-close') !== null", [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2]))
            p.click("#saleDrawer .sd-close")
            p.wait_for_function(hidden)
            # 2. clicking the dimmed area outside closes it (desktop: the page area on the left)
            if size["width"] > 600:
                p.click(".sh-row td:nth-child(2)")
                p.wait_for_function(shown)
                p.wait_for_timeout(500)
                self.assertEqual(p.evaluate("document.querySelector('.offcanvas-backdrop') && getComputedStyle(document.querySelector('.offcanvas-backdrop')).position"), "fixed")
                p.mouse.click(600, 400)
                p.wait_for_function(hidden)
                # ...including over the sidebar and the top bar
                p.click(".sh-row td:nth-child(2)")
                p.wait_for_function(shown)
                p.wait_for_timeout(500)
                p.mouse.click(120, 400)
                p.wait_for_function(hidden)
            # 3. Escape closes it
            p.click(".sh-row td:nth-child(2)")
            p.wait_for_function(shown)
            p.wait_for_timeout(500)
            p.keyboard.press("Escape")
            p.wait_for_function(hidden)
        self.assertEqual(self.errors, [])

    def test_dates_and_permissions_page_follow_the_page_language(self):
        import json
        import pathlib
        import tempfile
        p = self.page
        base = pathlib.Path(__file__).resolve().parents[2] / "translations"
        with tempfile.TemporaryDirectory() as tmp, self.settings(TRANSLATIONS_DIR=tmp):
            pathlib.Path(tmp, "fr.json").write_text((base / "fr.json").read_text(encoding="utf-8"), encoding="utf-8")
            self.context.add_cookies([{"name": "ui_lang", "value": "fr", "url": self.live_server_url}])
            p.goto(self.url("permissions_check"))
            p.wait_for_load_state("domcontentloaded")
            p.wait_for_function("() => document.querySelector('h1').textContent.trim() === 'Contrôle des autorisations'")
            self.assertIn("Personnes", p.inner_text("body"))
            # Dates and chart axes: only real dates change, the word "May" on its own does not.
            self.assertEqual(p.evaluate("window.uiDate('30 Nov')"), "30 nov.")
            self.assertEqual(p.evaluate("window.uiDate('Dec')"), "déc.")
            p.evaluate("""() => { const d = document.createElement('p'); d.id = 'dt';
                d.textContent = 'Closed 29 Dec 2026, 10:25 - May I help'; document.body.appendChild(d); }""")
            p.wait_for_function("() => document.getElementById('dt').textContent.includes('déc.')")
            self.assertEqual(p.inner_text("#dt"), "Closed 29 déc. 2026, 10:25 - May I help")
        self.assertEqual(self.errors, [])

    def test_checkout_adds_every_active_tax_and_discount_automatically(self):
        from decimal import Decimal

        from sales.models import Discount, Sale, Tax
        Tax.objects.create(business=self.business, name="VAT", tax_percentage=Decimal("15.00"), active=True)
        Tax.objects.create(business=self.business, name="Levy", tax_percentage=Decimal("2.50"), active=True)
        Discount.objects.create(business=self.business, name="Loyalty", percentage=Decimal("10.00"), active=True)
        p = self.page
        p.set_viewport_size({"width": 1366, "height": 800})
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        p.click(".product-item .enterprise-product-card >> nth=0")
        p.click("#viewCartBar")
        p.wait_for_selector("#cartPanel", state="visible")
        p.click("#openCheckoutBtn")
        p.wait_for_selector("#checkoutOverlay", state="visible")
        # nothing to pick: all three chips are already on and the total includes them
        self.assertEqual(p.locator("#taxPillRow .td-pill.active").count(), 2)
        self.assertEqual(p.locator("#discountPillRow .td-pill.active").count(), 1)
        sub = p.evaluate("parseFloat(document.getElementById('cartSubtotal').textContent.replace(/[^0-9.]/g, ''))")
        total = p.evaluate("parseFloat(document.getElementById('modalGrandTotal').textContent.replace(/[^0-9.]/g, ''))")
        self.assertAlmostEqual(total, sub * (1 + 0.175 - 0.10), delta=0.02)
        receipt = p.inner_text("#receiptLines")
        for text in ("VAT (15%)", "Levy (2.5%)", "Loyalty (10%)"):
            self.assertIn(text, receipt)
        self.assertEqual(p.locator("input[name=tax_ids]").count(), 2)
        # tapping a chip leaves it out of this sale, the "No Tax" chip clears the row
        p.click("#taxPillRow [data-tax-id]:not([data-tax-id='']) >> nth=1")
        self.assertEqual(p.locator("input[name=tax_ids]").count(), 1)
        p.click("#taxPillRow [data-tax-id='']")
        self.assertEqual(p.locator("input[name=tax_ids]").count(), 0)
        self.assertEqual(p.locator("#taxPillRow .td-pill.active").count(), 1)
        p.click("#taxPillRow [data-tax-id]:not([data-tax-id='']) >> nth=0")
        self.assertEqual(p.locator("#taxPillRow [data-tax-id='']").first.evaluate("e => e.classList.contains('active')"), False)
        self.assert_clean()
        self.assertEqual(Sale.objects.filter(business=self.business).count(), 0)

    def test_checkout_total_comes_from_the_server_for_inclusive_prices(self):
        from decimal import Decimal

        from sales.models import Discount, Tax
        self.business.tax_pricing, self.business.tax_base = "inclusive", "after_discount"
        self.business.save()
        Tax.objects.create(business=self.business, name="VAT", tax_percentage=Decimal("15.00"), active=True)
        Discount.objects.create(business=self.business, name="Loyalty", percentage=Decimal("10.00"), active=True)
        p = self.page
        p.set_viewport_size({"width": 1366, "height": 800})
        p.goto(self.url("sales"))
        p.wait_for_selector(".enterprise-product-card")
        p.click(".product-item .enterprise-product-card >> nth=0")
        p.click("#viewCartBar")
        p.click("#openCheckoutBtn")
        p.wait_for_selector("#checkoutOverlay", state="visible")
        p.wait_for_function("() => document.getElementById('receiptLines').textContent.includes('included')")
        sub = p.evaluate("parseFloat(document.getElementById('cartSubtotal').textContent.replace(/[^0-9.]/g, ''))")
        total = p.evaluate("parseFloat(document.getElementById('modalGrandTotal').textContent.replace(/[^0-9.]/g, ''))")
        self.assertAlmostEqual(total, sub * 0.9, delta=0.01)      # the price already holds the tax: only the discount comes off
        self.assert_clean()

