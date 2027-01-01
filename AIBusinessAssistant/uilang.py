"""Page language (offline).

The words shown on screen are translated in the browser from catalogs that ship with the app
(translations/<code>.json), so no internet or outside service is involved. English is the default and the
original text; if a sentence has no translation yet it simply stays in English.

* ``ui_language``   context processor: which language the visitor chose (cookie ``ui_lang``) and its direction.
* ``catalog``       serves /i18n/<code>.js, the translations for one language, cached until the file changes.
"""
import json
import re
import threading
from pathlib import Path

from django.conf import settings
from django.http import Http404, HttpResponse

COOKIE = "ui_lang"
# code, name in its own language, writing direction
LANGUAGES = (
    ("en", "English", "ltr"),
    ("fr", "Français", "ltr"),
    ("es", "Español", "ltr"),
    ("pt", "Português", "ltr"),
    ("ar", "العربية", "rtl"),
    ("tw", "Twi", "ltr"),
    ("ha", "Hausa", "ltr"),
)
_BY_CODE = {code: (name, direction) for code, name, direction in LANGUAGES}
_CODE_RE = re.compile(r"^[a-z]{2,3}$")
_cache = {}
_lock = threading.Lock()

# Month and weekday names for dates shown on screen and in documents (January first, Monday first).
_M_EN = ("January February March April May June July August September October November December").split()
_MS_EN = ("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec").split()
_D_EN = ("Monday Tuesday Wednesday Thursday Friday Saturday Sunday").split()
_DS_EN = ("Mon Tue Wed Thu Fri Sat Sun").split()
DATE_NAMES = {
    "fr": {
        "months": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split(),
        "months_short": "janv. févr. mars avr. mai juin juil. août sept. oct. nov. déc.".split(),
        "days": "lundi mardi mercredi jeudi vendredi samedi dimanche".split(),
        "days_short": "lun. mar. mer. jeu. ven. sam. dim.".split(),
    },
    "es": {
        "months": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split(),
        "months_short": "ene feb mar abr may jun jul ago sep oct nov dic".split(),
        "days": "lunes martes miércoles jueves viernes sábado domingo".split(),
        "days_short": "lun mar mié jue vie sáb dom".split(),
    },
    "pt": {
        "months": "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro".split(),
        "months_short": "jan fev mar abr mai jun jul ago set out nov dez".split(),
        "days": "segunda-feira terça-feira quarta-feira quinta-feira sexta-feira sábado domingo".split(),
        "days_short": "seg ter qua qui sex sáb dom".split(),
    },
    "ar": {
        "months": "يناير فبراير مارس أبريل مايو يونيو يوليو أغسطس سبتمبر أكتوبر نوفمبر ديسمبر".split(),
        "months_short": "يناير فبراير مارس أبريل مايو يونيو يوليو أغسطس سبتمبر أكتوبر نوفمبر ديسمبر".split(),
        "days": "الاثنين الثلاثاء الأربعاء الخميس الجمعة السبت الأحد".split(),
        "days_short": "الاثنين الثلاثاء الأربعاء الخميس الجمعة السبت الأحد".split(),
    },
    "tw": {
        "months": "Ɔpɛpɔn Ɔgyefoɔ Ɔbenem Oforisuo Kɔtɔnimma Ayɛwohomumu Kitawonsa Ɔsanaa Ɛbɔ Ahinime Obubuo Ɔpɛnimma".split(),
        "months_short": "Ɔpɛp Ɔgye Ɔben Ofor Kɔtɔ Ayɛw Kita Ɔsan Ɛbɔ Ahin Obub Ɔpɛn".split(),
        "days": "Dwowda Benada Wukuda Yawda Fida Memeneda Kwasida".split(),
        "days_short": "Dwo Ben Wuk Yaw Fid Mem Kwa".split(),
    },
    "ha": {
        "months": "Janairu Faburairu Maris Afirilu Mayu Yuni Yuli Agusta Satumba Oktoba Nuwamba Disamba".split(),
        "months_short": "Jan Fab Mar Afi May Yun Yul Agu Sat Okt Nuw Dis".split(),
        "days": "Litinin Talata Laraba Alhamis Jumma'a Asabar Lahadi".split(),
        "days_short": "Lit Tal Lar Alh Jum Asa Lah".split(),
    },
}
_MONTH_RX = re.compile(r"\b(" + "|".join(sorted(_M_EN + _MS_EN, key=len, reverse=True)) + r")\b")
_DAY_RX = re.compile(r"\b(" + "|".join(sorted(_D_EN + _DS_EN, key=len, reverse=True)) + r")\b")
_BEFORE_DAY_NUM = re.compile(r"\d{1,2}(?:st|nd|rd|th)?\s+$")
_AFTER_NUM = re.compile(r"^\s*(?:\d|,\s*\d)")


def translate_dates(text, code, loose=False):
    """Month and weekday names inside a date ("29 Dec 2026", "Mon, 29 Dec") into another language.
    A bare word such as "May" or "Sun" is only a date when a number sits next to it (or, with ``loose``, when it is the
    whole text, as on a chart axis). Returns None when nothing changed."""
    names = DATE_NAMES.get(code)
    if not names or not text:
        return None
    whole = text.strip()

    def month(m):
        word = m.group(1)
        before, after = m.string[: m.start()], m.string[m.end():]
        if not (_BEFORE_DAY_NUM.search(before) or _AFTER_NUM.match(after) or (loose and word == whole)):
            return word
        if word in _M_EN:
            return names["months"][_M_EN.index(word)]
        return names["months_short"][_MS_EN.index(word)]

    def day(m):
        word = m.group(1)
        after = m.string[m.end():]
        if not (_AFTER_NUM.match(after) or (loose and word == whole)):
            return word
        if word in _D_EN:
            return names["days"][_D_EN.index(word)]
        return names["days_short"][_DS_EN.index(word)]

    out = _DAY_RX.sub(day, text)
    out = _MONTH_RX.sub(month, out)
    return out if out != text else None


def catalog_dir():
    return Path(getattr(settings, "TRANSLATIONS_DIR", Path(settings.BASE_DIR) / "translations"))


def chosen_language(request):
    code = (request.COOKIES.get(COOKIE) or "en").lower() if request is not None else "en"
    return code if code in _BY_CODE else "en"


def ui_language(request):
    code = chosen_language(request)
    direction = _BY_CODE[code][1]
    version = _version(code) if code != "en" else 0
    return {
        "ui_lang": code,
        "ui_dir": direction,
        "ui_languages": LANGUAGES,
        "ui_catalog_url": "/i18n/%s.js?v=%s" % (code, version) if code != "en" else "",
    }


def _path(code):
    return catalog_dir() / (code + ".json")


def _version(code):
    try:
        return int(_path(code).stat().st_mtime)
    except OSError:
        return 0


def _load(code):
    """Translations for one language: only the sentences that differ from English."""
    path = _path(code)
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return {}
    with _lock:
        hit = _cache.get(code)
        if hit and hit[0] == stamp:
            return hit[1]
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        data = {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, str) and v.strip() and v != k}
        _cache[code] = (stamp, data)
        return data


def catalog(request, code):
    code = (code or "").lower()
    if not _CODE_RE.match(code) or code not in _BY_CODE or code == "en":
        raise Http404("Unknown language")
    payload = {"lang": code, "dir": _BY_CODE[code][1], "map": _load(code), "dates": DATE_NAMES.get(code)}
    body = "window.__I18N=" + json.dumps(payload, ensure_ascii=False).replace("</", "<\\/") + ";"
    response = HttpResponse(body, content_type="application/javascript; charset=utf-8")
    response["Cache-Control"] = "public, max-age=3600"
    return response


# ---------------------------------------------------------------------------------------------------------------
# Documents (receipts, invoices, PDFs, e-mailed summaries)
# ---------------------------------------------------------------------------------------------------------------
# PDF files are drawn with the standard PDF fonts, which have no Arabic, Twi or Hausa letters, so PDFs fall back to
# English for those. Screens, receipts shown in the browser and e-mails support every language.
PDF_LANGUAGES = ("en", "fr", "es", "pt")
_placeholder = re.compile(r"\{(\d+)\}")
_compiled = {}


def valid_language(code):
    code = (code or "").strip().lower()
    return code if code in _BY_CODE else ""


def document_language(request, business):
    """?lang=xx on the address wins (the language picker on a receipt), then the business setting, else English."""
    picked = valid_language(request.GET.get("lang")) if request is not None else ""
    return picked or valid_language(getattr(business, "document_language", "")) or "en"


def _norm(text):
    return re.sub(r"\s+", " ", text).strip()


def _patterns(code):
    data = _load(code)
    hit = _compiled.get(code)
    if hit and hit[0] is data:
        return hit[1]
    patterns = []
    for key, value in data.items():
        if "{" not in key:
            continue
        order, literal, parts = [], "", []
        for part in re.split(r"(\{\d+\})", key):
            m = _placeholder.fullmatch(part)
            if m:
                order.append(m.group(1))
                parts.append("(.+?)")
            else:
                literal = part if len(part) > len(literal) else literal
                parts.append(re.escape(part))
        patterns.append((len(literal), literal, re.compile("^" + "".join(parts) + "$"), value, order))
    patterns.sort(key=lambda p: -p[0])
    _compiled[code] = (data, patterns)
    return patterns


def translate_text(text, code):
    """Translate one sentence (or a sentence with numbers/names in it). Unknown text is returned unchanged."""
    code = valid_language(code)
    if not text or not code or code == "en":
        return text
    n = _norm(text)
    if not n:
        return text
    data = _load(code)
    out = data.get(n)
    if out is None:
        for _len, literal, rx, value, order in _patterns(code):
            if literal and literal not in n:
                continue
            m = rx.match(n)
            if m:
                out = _placeholder.sub(
                    lambda g: data.get(m.group(order.index(g.group(1)) + 1), m.group(order.index(g.group(1)) + 1))
                    if g.group(1) in order else g.group(0), value)
                break
    if out is None:
        out = translate_dates(n, code)
    if out is None:
        return text
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()):]
    return lead + out + trail


_TEXT_NODE = re.compile(r">([^<>]+)<")
_SKIP_BLOCK = re.compile(r"<(style|script)\b.*?</\1>", re.S | re.I)
_ATTR = re.compile(r'\b(placeholder|title|alt|aria-label)="([^"]+)"')


def translate_html(html, code):
    """Translate the visible text of a rendered HTML page (used for PDFs and e-mails)."""
    code = valid_language(code)
    if not html or not code or code == "en":
        return html
    saved = []

    def stash(m):
        saved.append(m.group(0))
        return "<!--keep%d-->" % (len(saved) - 1)

    html = _SKIP_BLOCK.sub(stash, html)

    def node(m):
        raw = m.group(1)
        import html as _h
        plain = _h.unescape(raw)
        out = translate_text(plain, code)
        if out == plain:
            return m.group(0)
        return ">" + _h.escape(out, quote=False) + "<"

    html = _TEXT_NODE.sub(node, html)
    html = _ATTR.sub(lambda m: '%s="%s"' % (m.group(1), translate_text(m.group(2), code).replace('"', "&quot;")), html)
    for i, block in enumerate(saved):
        html = html.replace("<!--keep%d-->" % i, block)
    return html


def pdf_safe(code):
    code = valid_language(code) or "en"
    return code if code in PDF_LANGUAGES else "en"


def direction(code):
    return _BY_CODE.get(valid_language(code) or "en", ("", "ltr"))[1]


def document_context(request, business):
    """Template values that put a whole page into the document language (receipts and invoices shown on screen)."""
    code = document_language(request, business)
    return {
        "doc_mode": True, "doc_lang": code,
        "ui_lang": code, "ui_dir": direction(code),
        "ui_catalog_url": "/i18n/%s.js?v=%s" % (code, _version(code)) if code != "en" else "",
    }
