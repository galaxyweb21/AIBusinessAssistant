"""Collects every piece of on-screen English text so it can be translated.

Reads the templates (text, placeholders, titles, aria-labels, alt text, button values), the page scripts
(quoted messages) and the messages the server sends, and writes translations/en.json (a sorted list).
Run:  python scripts/i18n_extract.py
"""
import html
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "translations" / "en.json"
SKIP_TAGS = {"script", "style", "textarea", "code", "pre", "svg", "title_ignore"}
ATTRS = ("placeholder", "title", "aria-label", "alt", "data-original-title", "data-bs-original-title")
TAG_RE = re.compile(r"\{%.*?%\}|\{#.*?#\}", re.S)
VAR_RE = re.compile(r"\{\{.*?\}\}", re.S)


def clean(text):
    """Turn template text into the sentence a person sees, with {0}, {1}... for variables."""
    parts = []
    for seg in TAG_RE.split(text):
        n = [0]

        def sub(_m):
            i = n[0]
            n[0] += 1
            return "{%d}" % i

        seg = VAR_RE.sub(sub, html.unescape(seg))
        seg = re.sub(r"\s+", " ", seg).strip()
        parts.append(seg)
    return [p for p in parts if keep(p)]


def keep(s):
    if len(s) < 2 or len(s) > 300:
        return False
    letters = re.sub(r"\{\d+\}", "", s)
    if len(re.findall(r"[A-Za-z]", letters)) < 2:
        return False
    if re.fullmatch(r"[\w./:#?&=%-]+\.(css|js|png|jpg|svg|html)", s):
        return False
    if s.startswith(("http", "/", "#", "{{", "{%")):
        return False
    if re.search(r"[{};]=?|=>|\bfunction\b|\bvar\b|\bconst\b|px\b.*;", s) and not re.search(r"\{\d+\}", s):
        return False
    return True


class P(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.found = set()
        self.stack = []

    def handle_starttag(self, tag, attrs):
        if tag not in ("br", "img", "input", "meta", "link", "hr"):
            self.stack.append(tag)
        d = dict(attrs)
        for a in ATTRS:
            if d.get(a):
                self.found.update(clean(d[a]))
        if tag == "input" and (d.get("type") or "").lower() in ("submit", "button") and d.get("value"):
            self.found.update(clean(d["value"]))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()

    def handle_endtag(self, tag):
        while self.stack:
            if self.stack.pop() == tag:
                break

    def handle_data(self, data):
        if any(t in SKIP_TAGS for t in self.stack):
            return
        self.found.update(clean(data))

    def handle_entityref(self, name):
        self.handle_data("&%s;" % name)

    def handle_charref(self, name):
        self.handle_data("&#%s;" % name)


def from_templates(found):
    for path in (ROOT / "templates").rglob("*.html"):
        p = P()
        try:
            p.feed(path.read_text(encoding="utf-8"))
        except Exception as exc:  # keep going; report it
            print("could not read", path, exc, file=sys.stderr)
        found.update(p.found)


JS_STR = re.compile(r"""(?<![\w$.])(['"`])((?:\\.|(?!\1).){4,160}?)\1""")


TR_RE = re.compile(r"""\{%\s*tr\s+(['"])(.+?)\1""")


def from_tr_tags(found):
    """Text written as {% tr "..." %} in templates (used by the e-mail summaries)."""
    for path in list((ROOT / "templates").rglob("*.html")) + list((ROOT / "templates").rglob("*.txt")):
        for m in TR_RE.finditer(path.read_text(encoding="utf-8")):
            found.add(m.group(2))


def from_scripts(found):
    names = ["pos-page", "dashboard-page", "sales-history-page", "category-page", "sidebar", "stocktake",
             "session-guard", "actions", "enterprise", "pos-supermarket", "table-cards"]
    for n in names:
        f = ROOT / "static" / "js" / (n + ".js")
        if not f.exists():
            continue
        for m in JS_STR.finditer(f.read_text(encoding="utf-8")):
            s = m.group(2).replace("\\'", "'").replace('\\"', '"')
            s = re.sub(r"\$\{[^}]*\}", "{0}", s)
            if re.fullmatch(r"[A-Z][A-Za-z' ,.!?:{}0-9-]+", s) and " " in s or re.fullmatch(r"[A-Z][a-z]+(?:…|\.\.\.)?", s):
                if keep(s):
                    found.add(s.strip())


MSG = re.compile(r"""messages\.(?:success|error|warning|info)\(\s*request\s*,\s*(f?)(['"])((?:\\.|(?!\2).)+)\2""")


def from_python(found):
    for path in ROOT.rglob("*.py"):
        if any(x in path.parts for x in ("tests", "migrations", "venv", "node_modules", "staticfiles")):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except Exception:
            continue
        for m in MSG.finditer(text):
            s = m.group(3)
            if m.group(1):
                n = [0]

                def sub(_m):
                    i = n[0]
                    n[0] += 1
                    return "{%d}" % i

                s = re.sub(r"\{[^}]*\}", sub, s)
            if keep(s):
                found.add(s.strip())


def from_readiness(found):
    """Page names and sentences written in accounts/rbac_readiness.py (the Permissions check page)."""
    import ast
    tree = ast.parse((ROOT / "accounts" / "rbac_readiness.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "LABELS" for t in node.targets):
            found.update(v.value for v in node.value.values if isinstance(v, ast.Constant))
        elif isinstance(node, ast.FunctionDef) and node.name == "build":
            inside = {id(c) for j in ast.walk(node) if isinstance(j, ast.JoinedStr) for c in j.values}
            for sub in ast.walk(node):
                if id(sub) in inside:
                    continue
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and len(sub.value) > 25 and " " in sub.value:
                    found.add(sub.value)
                elif isinstance(sub, ast.JoinedStr):
                    out, n = "", 0
                    for part in sub.values:
                        if isinstance(part, ast.Constant):
                            out += part.value
                        else:
                            out += "{%d}" % n
                            n += 1
                    found.add(out)
    found.discard("(removed user)")
    found.add("(removed user)")


def main():
    found = set()
    from_readiness(found)
    from_templates(found)
    from_tr_tags(found)
    from_scripts(found)
    from_python(found)
    extra = ROOT / "translations" / "extra_strings.txt"
    if extra.exists():
        found.update(l.strip() for l in extra.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#"))
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(sorted(found, key=lambda s: (s.lower(), s)), indent=1, ensure_ascii=False), encoding="utf-8")
    print(len(found), "strings ->", OUT)


if __name__ == "__main__":
    main()
