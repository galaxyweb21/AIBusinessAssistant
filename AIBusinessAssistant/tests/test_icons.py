import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from dashboard.text_utils import strip_emoji

FA = Path(settings.BASE_DIR) / "static" / "plugins" / "fontawesome-free"


class IconAssetTests(SimpleTestCase):
    def test_real_font_awesome_is_installed(self):
        css = (FA / "css" / "all.min.css").read_text(encoding="utf-8")
        self.assertIn("Font Awesome Free", css)
        self.assertGreater(len(css), 50_000)
        for name in ("fa-solid-900", "fa-regular-400", "fa-brands-400"):
            self.assertTrue((FA / "webfonts" / f"{name}.woff2").exists(), name)
        self.assertTrue((FA / "LICENSE.txt").exists())

    def test_no_emoji_glyphs_in_css_content(self):
        css = (FA / "css" / "all.min.css").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r'content:"[\U0001F300-\U0001FAFF\u2600-\u27BF]', css))

    def test_every_icon_class_used_exists(self):
        css = (FA / "css" / "all.min.css").read_text(encoding="utf-8")
        used = set()
        for sub in ("templates", "static/js"):
            for p in (Path(settings.BASE_DIR) / sub).rglob("*"):
                if p.suffix in (".html", ".js"):
                    used |= set(re.findall(r"\bfa-([a-z0-9-]+)", p.read_text(encoding="utf-8", errors="ignore")))
        generic = {"spin", "fw", "lg", "sm", "xs", "2x", "3x", "4x", "5x", "pulse", "solid", "regular", "brands", "ul", "li"}
        missing = sorted(n for n in used - generic if f".fa-{n}" not in css)
        self.assertEqual(missing, [])

    def test_templates_have_no_literal_icon_glyphs(self):
        pat = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]")
        bad = []
        for p in (Path(settings.BASE_DIR) / "templates").rglob("*.html"):
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if pat.search(line):
                    bad.append(f"{p.name}:{i}")
        self.assertEqual(bad, [])


class StripEmojiTests(SimpleTestCase):
    def test_strips_pictographs_and_tidies_headings(self):
        self.assertEqual(strip_emoji("### \u26a0\ufe0f Risks\n\U0001F4CA Heading"), "### Risks\nHeading")

    def test_keeps_currency_and_plain_text(self):
        self.assertEqual(strip_emoji("Total GH\u00a20.00 \u2014 ok"), "Total GH\u00a20.00 \u2014 ok")
        self.assertIsNone(strip_emoji(None))
