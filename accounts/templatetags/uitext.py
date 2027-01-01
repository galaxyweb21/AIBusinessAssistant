"""{% tr "Total takings: {0}" amount %} - text in the language of the document being written (``doc_lang`` in the
template context). Without a language, or without a translation, the English text is used."""
from django import template

from AIBusinessAssistant.uilang import translate_text

register = template.Library()


@register.simple_tag(takes_context=True)
def tr(context, text, *args):
    out = translate_text(text, context.get("doc_lang") or "en")
    for i, value in enumerate(args):
        out = out.replace("{%d}" % i, str(value))
    return out
