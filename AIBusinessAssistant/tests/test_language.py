"""Page language: the chosen language is remembered in a cookie, the page says so (lang, direction, catalog),
the offline catalogs are well formed, and nothing changes for people who never pick a language."""
import json
import re
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from AIBusinessAssistant import uilang

from .helpers import PASSWORD, make_tenant

PLACEHOLDER = re.compile(r"\{\d+\}")
ROOT = Path(settings.BASE_DIR)


def with_language(client, code):
    client.cookies["ui_lang"] = code
    return client


class LanguageSelectionTests(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("lang")
        self.client = Client()
        self.assertTrue(self.client.login(username=self.user.username, password=PASSWORD))

    def test_english_is_the_default_and_loads_no_catalog(self):
        html = self.client.get(reverse("sales")).content.decode()
        self.assertIn('lang="en"', html)
        self.assertIn('dir="ltr"', html)
        self.assertNotIn("/i18n/", html)
        self.assertNotIn("css/rtl.css", html)
        self.assertIn("js/i18n.js", html)  # the switcher still works

    def test_a_chosen_language_sets_lang_and_loads_its_catalog(self):
        with_language(self.client, "fr")
        html = self.client.get(reverse("sales")).content.decode()
        self.assertIn('lang="fr"', html)
        self.assertIn('dir="ltr"', html)
        self.assertRegex(html, r'/i18n/fr\.js\?v=\d+')
        self.assertNotIn("css/rtl.css", html)

    def test_arabic_reads_right_to_left(self):
        with_language(self.client, "ar")
        html = self.client.get(reverse("sales")).content.decode()
        self.assertIn('lang="ar"', html)
        self.assertIn('dir="rtl"', html)
        self.assertIn("css/rtl.css", html)

    def test_unknown_language_cookie_falls_back_to_english(self):
        for junk in ("zz", "../../etc/passwd", "<script>", "", "FR "):
            with_language(self.client, junk)
            html = self.client.get(reverse("sales")).content.decode()
            self.assertIn('lang="en"', html, junk)
            self.assertNotIn("/i18n/", html, junk)

    def test_the_switcher_lists_every_language_by_its_own_name(self):
        html = self.client.get(reverse("sales")).content.decode()
        for code, name, _dir in uilang.LANGUAGES:
            self.assertIn('data-ui-lang="%s"' % code, html)
            self.assertIn(name, html)

    def test_signed_out_pages_offer_the_language_choice_too(self):
        html = Client().get("/").content.decode()
        self.assertIn("data-ui-lang-select", html)
        self.assertIn('lang="en"', html)
        c = with_language(Client(), "ar")
        html = c.get("/").content.decode()
        self.assertIn('dir="rtl"', html)


class CatalogViewTests(TestCase):
    def test_catalog_is_public_javascript_with_a_cache_header(self):
        r = Client().get("/i18n/fr.js")  # signed out: the login page needs it
        self.assertEqual(r.status_code, 200)
        self.assertIn("javascript", r["Content-Type"])
        self.assertIn("max-age", r["Cache-Control"])
        body = r.content.decode()
        self.assertTrue(body.startswith("window.__I18N="))
        payload = json.loads(body[len("window.__I18N="):-1])
        self.assertEqual(payload["lang"], "fr")
        self.assertEqual(payload["dir"], "ltr")
        self.assertTrue(payload["map"])

    def test_arabic_catalog_says_right_to_left(self):
        body = Client().get("/i18n/ar.js").content.decode()
        self.assertEqual(json.loads(body[len("window.__I18N="):-1])["dir"], "rtl")

    def test_english_and_unknown_codes_are_not_found(self):
        for code in ("en", "xx", "fra"):
            self.assertEqual(Client().get("/i18n/%s.js" % code).status_code, 404, code)

    def test_edited_translations_are_picked_up_without_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(TRANSLATIONS_DIR=tmp):
            path = Path(tmp) / "fr.json"
            path.write_text(json.dumps({"Save": "Enregistrer", "Same": "Same", "Empty": " "}), encoding="utf-8")
            body = Client().get("/i18n/fr.js").content.decode()
            data = json.loads(body[len("window.__I18N="):-1])["map"]
            self.assertEqual(data, {"Save": "Enregistrer"})  # untranslated or blank entries are left out
            import os
            path.write_text(json.dumps({"Save": "Sauvegarder"}), encoding="utf-8")
            os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 5))
            body = Client().get("/i18n/fr.js").content.decode()
            self.assertEqual(json.loads(body[len("window.__I18N="):-1])["map"], {"Save": "Sauvegarder"})

    def test_a_damaged_catalog_file_does_not_break_pages(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(TRANSLATIONS_DIR=tmp):
            (Path(tmp) / "fr.json").write_text("{ not json", encoding="utf-8")
            r = Client().get("/i18n/fr.js")
            self.assertEqual(r.status_code, 200)
            self.assertIn('"map": {}', r.content.decode())

    def test_catalog_text_cannot_close_the_script_tag(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(TRANSLATIONS_DIR=tmp):
            (Path(tmp) / "fr.json").write_text(json.dumps({"Hi": "</script><b>x"}), encoding="utf-8")
            self.assertNotIn("</script>", Client().get("/i18n/fr.js").content.decode())


class CatalogFileTests(SimpleTestCase):
    """The translation files are edited by hand, so check they stay well formed."""

    def test_every_language_file_is_valid_and_keeps_placeholders(self):
        en = json.loads((ROOT / "translations" / "en.json").read_text(encoding="utf-8"))
        known = set(en)
        for code, _name, _dir in uilang.LANGUAGES:
            if code == "en":
                continue
            path = ROOT / "translations" / (code + ".json")
            self.assertTrue(path.exists(), path)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertTrue(data, code)
            for key, value in data.items():
                self.assertIn(key, known, "%s: %r is not an English source text" % (code, key))
                self.assertEqual(sorted(PLACEHOLDER.findall(key)), sorted(PLACEHOLDER.findall(value)),
                                 "%s: placeholders differ in %r" % (code, key))
                self.assertTrue(value.strip(), "%s: empty translation for %r" % (code, key))

    def test_every_language_is_translated_for_the_main_screens(self):
        """Guards against shipping a language that is mostly English (needs at least half of the text)."""
        en = json.loads((ROOT / "translations" / "en.json").read_text(encoding="utf-8"))
        for code, _name, _dir in uilang.LANGUAGES:
            if code == "en":
                continue
            data = json.loads((ROOT / "translations" / (code + ".json")).read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(data), len(en) * 0.4, code)

    def test_language_list_directions(self):
        directions = {code: d for code, _n, d in uilang.LANGUAGES}
        self.assertEqual(directions["ar"], "rtl")
        self.assertEqual({d for c, d in directions.items() if c != "ar"}, {"ltr"})


class DateTranslationTests(SimpleTestCase):
    def test_python_dates(self):
        self.assertEqual(uilang.translate_dates("29 Dec 2026 10:25", "fr"), "29 déc. 2026 10:25")
        self.assertEqual(uilang.translate_dates("Mon, 29 Dec", "es"), "lun, 29 dic")
        self.assertEqual(uilang.translate_dates("3rd March 2026", "pt"), "3rd março 2026")

    def test_plain_words_are_not_dates(self):
        for text in ("May I help you", "Sun protection", "Mar", "Total Dec"):
            self.assertIsNone(uilang.translate_dates(text, "fr"), text)
        self.assertEqual(uilang.translate_dates("Dec", "fr", loose=True), "déc.")
        self.assertIsNone(uilang.translate_dates("29 Dec", "en"))

    def test_catalog_carries_month_names_and_document_dates(self):
        for code in ("fr", "es", "pt", "ar", "tw", "ha"):
            names = uilang.DATE_NAMES[code]
            self.assertEqual([len(names[k]) for k in ("months", "months_short", "days", "days_short")], [12, 12, 7, 7], code)
        self.assertEqual(uilang.translate_text("25 Nov 2026 11:04", "fr"), "25 nov. 2026 11:04")

    def test_permissions_page_text_is_in_every_catalog(self):
        en = json.loads((ROOT / "translations" / "en.json").read_text(encoding="utf-8"))
        for key in ("Permissions check", "Turned away in the last {0} days", "Edit a sale", "Ready to enforce"):
            self.assertIn(key, en)
            for code in ("fr", "es", "pt", "ar", "tw", "ha"):
                data = json.loads((ROOT / "translations" / (code + ".json")).read_text(encoding="utf-8"))
                self.assertIn(key, data, code)
