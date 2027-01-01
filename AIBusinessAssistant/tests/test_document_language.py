"""Receipts, invoices, PDFs and e-mailed summaries follow the business's document language (or ?lang=),
never the language of the screen the cashier happens to be using."""
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts import digest
from AIBusinessAssistant import uilang
from business.forms import BusinessForm
from sales.models import Sale

from .helpers import PASSWORD, make_product, make_tenant


class TranslateHelpers(TestCase):
    def test_exact_text_text_with_numbers_and_unknown_text(self):
        self.assertEqual(uilang.translate_text("Total:", "fr"), "Total :")
        self.assertEqual(uilang.translate_text("{0} sold".replace("{0}", "5"), "fr"), "5 vendus")
        self.assertEqual(uilang.translate_text(" Total: ", "fr"), " Total : ")  # spaces around the text are kept
        self.assertEqual(uilang.translate_text("A product name nobody translated", "fr"), "A product name nobody translated")
        self.assertEqual(uilang.translate_text("Total:", "en"), "Total:")
        self.assertEqual(uilang.translate_text("Total:", "zz"), "Total:")

    def test_html_text_is_translated_but_markup_styles_and_scripts_are_not(self):
        html = '<style>.x{content:"Total:"}</style><p class="Total:" title="Total:">Total:</p><script>var s="Total:";</script>'
        out = uilang.translate_html(html, "fr")
        self.assertIn(">Total :<", out)
        self.assertIn('title="Total :"', out)
        self.assertIn('class="Total:"', out)
        self.assertIn('content:"Total:"', out)
        self.assertIn('var s="Total:";', out)

    def test_html_text_with_ampersands_survives(self):
        self.assertEqual(uilang.translate_html("<p>Tom &amp; Jerry</p>", "fr"), "<p>Tom &amp; Jerry</p>")

    def test_pdfs_only_use_languages_the_standard_fonts_can_draw(self):
        self.assertEqual([uilang.pdf_safe(c) for c in ("fr", "es", "pt", "en")], ["fr", "es", "pt", "en"])
        self.assertEqual([uilang.pdf_safe(c) for c in ("ar", "tw", "ha", "zz", "")], ["en"] * 5)


class BusinessSettingTests(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("docs")

    def test_default_is_english_and_the_form_saves_a_choice(self):
        self.assertEqual(self.business.document_language, "en")
        form = BusinessForm({"name": "Docs Ltd", "description": "d", "business_type": "Shop", "document_language": "fr"}, instance=self.business)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().document_language, "fr")

    def test_unknown_language_is_rejected_and_blank_means_english(self):
        bad = BusinessForm({"name": "Docs Ltd", "description": "d", "business_type": "Shop", "document_language": "zz"}, instance=self.business)
        self.assertFalse(bad.is_valid())
        blank = BusinessForm({"name": "Docs Ltd", "description": "d", "business_type": "Shop", "document_language": ""}, instance=self.business)
        self.assertTrue(blank.is_valid())
        self.assertEqual(blank.save().document_language, "en")


class DocumentTests(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("docs2")
        self.soap = make_product(self.business, "Soap", stock=50, cost="2.00", price="10.00")
        self.client = Client()
        self.client.login(username=self.user.username, password=PASSWORD)
        self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed",
                                            "product_id": [str(self.soap.pk)], "quantity": ["2"]})
        self.sale = Sale.objects.get(business=self.business)

    def receipt(self, **query):
        return self.client.get(reverse("pos_receipt", args=[self.sale.pk]), query).content.decode()

    def test_receipt_ignores_the_screen_language_and_follows_the_business(self):
        self.client.cookies["ui_lang"] = "ar"                       # the cashier's own screen is Arabic
        html = self.receipt()
        self.assertIn('lang="en"', html)
        self.assertNotIn("/i18n/", html)
        self.assertNotIn("css/rtl.css", html)
        self.business.document_language = "es"
        self.business.save()
        html = self.receipt()
        self.assertIn('lang="es"', html)
        self.assertIn("/i18n/es.js", html)

    def test_receipt_picker_changes_only_this_document(self):
        html = self.receipt(lang="ar")
        self.assertIn('lang="ar"', html)
        self.assertIn('dir="rtl"', html)
        self.assertIn("data-doc-lang-select", html)
        self.assertNotIn("data-ui-lang-select", html)
        self.assertIn('lang="en"', self.receipt(lang="zz"))         # junk in the address is ignored

    def test_pdfs_are_produced_in_every_language_with_font_safe_fallback(self):
        for lang in ("en", "fr", "ar"):
            r = self.client.get(reverse("sale_pdf", args=[self.sale.pk]), {"lang": lang})
            self.assertEqual(r.status_code, 200, lang)
            self.assertEqual(r["Content-Type"], "application/pdf")
            self.assertTrue(r.content.startswith(b"%PDF"))
        r = self.client.get(reverse("sales_report_pdf"), {"lang": "pt"})
        self.assertEqual(r.status_code, 200)

    def test_summary_email_follows_the_business_language(self):
        day = timezone.localdate()
        subject, text, html = digest.render(self.business, "daily", day)
        self.assertIn("Daily sales summary", subject)
        self.assertIn("Total takings", text)
        self.assertIn('lang="en"', html)
        self.business.document_language = "fr"
        self.business.save()
        subject, text, html = digest.render(self.business, "weekly", day)
        self.assertIn("Récapitulatif hebdomadaire des ventes", subject)
        self.assertNotIn("Total takings", text)
        self.assertNotIn("Weekly sales summary", html)
        self.assertIn(self.business.name, subject)
        self.assertIn('lang="fr"', html)

    def test_arabic_summary_email_reads_right_to_left(self):
        self.business.document_language = "ar"
        self.business.save()
        _s, _t, html = digest.render(self.business, "daily", timezone.localdate())
        self.assertIn('dir="rtl"', html)
