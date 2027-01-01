"""Presentation helpers for AI text."""
import re

# Pictographs, dingbats, arrows, variation selectors and joiners.
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]+"
)


def strip_emoji(text):
    """Remove emoji from text shown in the UI (icons are drawn by Font Awesome)."""
    if not text:
        return text
    cleaned = _EMOJI.sub("", text)
    # tidy gaps left behind, e.g. "###  Risks" or a line starting with a space
    cleaned = re.sub(r"(?m)^(#{1,6})[ \t]+", r"\1 ", cleaned)
    cleaned = re.sub(r"(?m)^[ \t]+(?=\S)", "", cleaned)
    return cleaned
