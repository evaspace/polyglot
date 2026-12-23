"""Translate an HTML page string in place: text nodes and a few attributes, nothing else.

Pure functions, regex based on purpose: every byte outside a replaced string stays identical,
which a parser round-trip would not guarantee.
"""
import html as htmllib
import re
from typing import Callable
from urllib.parse import urljoin

from .keys import MATH, denormalise, is_name, normalise, ordinal_suffix

Lookup = Callable[[str], "str | None"]

# Elements whose content is never translated. Their opening tag still is (placeholder on textarea).
_RAW = ("script", "style", "code", "pre", "kbd", "samp", "textarea", "svg", "math", "noscript")
_OPEN = re.compile(r"<!--|<(%s)\b[^>]*>|<([a-zA-Z][\w-]*)\b[^>]*?(?:\stranslate=\"no\"|\sclass=\"[^\"]*\bnotranslate\b[^\"]*\")[^>]*>"
                   % "|".join(_RAW), re.I)
# \A and \Z: a piece starts or ends at a notranslate element, with text touching it
_TEXT = re.compile(r"(?:(?<=>)|\A)((?:[^<]|<(?![a-zA-Z/!?]))+)(?=<|\Z)")
_ORDINAL = re.compile(r"(\d+)(?:er|re|e)")
_ATTR = re.compile(r'(\s(?:alt|title|placeholder|aria-label)=")([^"]+)(")')
_META = re.compile(r'(<meta\s+(?:name|property)="(?:description|og:title|og:description|twitter:title|twitter:description)"'
                   r'\s+content=")([^"]+)(")', re.I)
_INPUT = re.compile(r'<input\b[^>]*\stype="(?:submit|button|reset)"[^>]*>', re.I)
_VALUE = re.compile(r'(\svalue=")([^"]+)(")')
_LINK = re.compile(r'(\s(?:href|action|formaction)=")(/(?!/)[^"]*)(")')
_ANCHOR = re.compile(r'(<a\b[^>]*?\shref="([^"]*)"[^>]*)>([^<>]+)(?=</a>)', re.I)
_BASE = re.compile(r'<base\b[^>]*\shref="(/[^"]*)"', re.I)
_RELATIVE = re.compile(r'(<a\b[^>]*?\shref=")((?:\./|#)[^"]*)(")', re.I)
_HTML_LANG = re.compile(r"<html\b[^>]*>", re.I)
_WORD = re.compile(r"[^\W\d_]{2,}")
LONG = 480  # longer texts are split into sentences (the store never queues keys over 500 characters)
_SENTENCE = re.compile(r"(?<=[.!?…:;])\s+(?=[^\W\d_«\"(])")


def _segments(page: str):
    """Yield (translatable, text) pieces; raw elements, notranslate elements and comments are not translatable."""
    pos = 0
    while True:
        m = _OPEN.search(page, pos)
        if not m:
            yield True, page[pos:]
            return
        if m.group(0) == "<!--":
            end = page.find("-->", m.end())
            end = len(page) if end < 0 else end + 3
            yield True, page[pos:m.start()]
            yield False, page[m.start():end]
        else:
            tag = (m.group(1) or m.group(2)).lower()
            end = _close(page, tag, m.end())
            if m.group(1):  # raw element: opening tag is translatable, content is not
                yield True, page[pos:m.end()]
                yield False, page[m.end():end]
            else:
                yield True, page[pos:m.start()]
                yield False, page[m.start():end]
        pos = end


def _close(page: str, tag: str, start: int) -> int:
    """Index just after the matching </tag> (nesting counted), or end of page."""
    depth, tok = 1, re.compile(r"<(/?)%s\b[^>]*>" % re.escape(tag), re.I)
    for m in tok.finditer(page, start):
        if m.group(0).endswith("/>") and not m.group(1):
            continue
        depth += -1 if m.group(1) else 1
        if depth == 0:
            return m.end()
    return len(page)


def _sentences(text: str) -> list[str]:
    """Split at sentence ends, never inside a LaTeX formula."""
    math, out, pos = [m.span() for m in MATH.finditer(text)], [], 0
    for m in _SENTENCE.finditer(text):
        if not any(a < m.start() < b for a, b in math):
            out.append(text[pos:m.start()])
            pos = m.end()
    return [x for x in [*out, text[pos:]] if x]


def _texts(part: str):
    yield from (m.group(1) for m in _TEXT.finditer(part))
    yield from (m.group(2) for m in _ATTR.finditer(part))
    yield from (m.group(2) for m in _META.finditer(part))
    for tag in _INPUT.finditer(part):
        yield from (m.group(2) for m in _VALUE.finditer(tag.group(0)))


def strings(page: str) -> list[str]:
    """Unique normalised keys with at least one real word, in document order."""
    keys = [normalise(t)[0] for ok, part in _segments(page) if ok for t in _texts(part)]
    return list(dict.fromkeys(k for k in keys if _WORD.search(k)))


def protect_links(page: str, name_of: Callable[[str], "str | None"]) -> str:
    """Mark links whose whole text is the name their URL is about (<a href="/prenom/marie/">Marie</a>)."""
    def sub(m):
        name = name_of(htmllib.unescape(m.group(2)))
        if name and "translate=" not in m.group(1) and is_name(htmllib.unescape(m.group(3)).strip(), name):
            return f'{m.group(1)} translate="no">{m.group(3)}'
        return m.group(0)
    return _ANCHOR.sub(sub, page)


def translate(page: str, lookup: Lookup, lang: str, prefix: str | None,
              name: str | None = None) -> tuple[str, list[str]]:
    """Return (translated page, missing keys). With a prefix like "/en", also rewrite internal
    page links (not assets, not //host) and set <html lang>. name: slug of the name the page is about, kept as is."""
    missing = []

    def tr(raw):
        if m := _ORDINAL.fullmatch(raw.strip()):
            return _ordinal(m.group(1), lang)
        key, numbers = normalise(raw, name)
        if not _WORD.search(key):
            return None
        if len(key) > LONG:
            # long paragraph: one key per sentence, shown once every sentence is known
            pieces = _sentences(" ".join(raw.split()))
            if len(pieces) > 1:
                done = [tr(x) for x in pieces]
                return None if any(d is None and _WORD.search(x) for d, x in zip(done, pieces)) \
                    else " ".join(d if d is not None else x for d, x in zip(done, pieces))
        found = lookup(key)
        if found is None:
            missing.append(key)
            return None
        return denormalise(found, numbers)

    def sub_text(m):
        raw = m.group(1)
        new = tr(raw)
        if new is None:
            return m.group(0)
        lead, trail = raw[:len(raw) - len(raw.lstrip())], raw[len(raw.rstrip()):]
        return lead + htmllib.escape(new, quote=False) + trail

    def sub_attr(m):
        new = tr(m.group(2))
        return m.group(1) + htmllib.escape(new) + m.group(3) if new is not None else m.group(0)

    def sub_link(m):
        url = m.group(2)
        path = re.split(r"[?#]", url, maxsplit=1)[0]
        if "." in path.rsplit("/", 1)[-1] or path == prefix or path.startswith(prefix + "/"):
            return m.group(0)
        return m.group(1) + prefix + url + m.group(3)

    base = _BASE.search(page) if prefix else None

    def links(part):
        if base:  # <base href="/"> sends relative links out of the language: make them absolute first
            part = _RELATIVE.sub(lambda m: m.group(1) + urljoin(base.group(1), m.group(2)) + m.group(3), part)
        return _LINK.sub(sub_link, part)

    out = []
    for ok, part in _segments(page):
        if ok:
            part = _TEXT.sub(sub_text, part)
            part = _ATTR.sub(sub_attr, part)
            part = _META.sub(sub_attr, part)
            part = _INPUT.sub(lambda t: _VALUE.sub(sub_attr, t.group(0)), part)
            if prefix:
                part = links(part)
        elif prefix and (m := _OPEN.match(part)) and m.group(2):  # notranslate element: its links stay in the language
            part = links(part)
        out.append(part)
    page = "".join(out)
    if prefix:
        page = _HTML_LANG.sub(lambda m: _set_lang(m.group(0), lang), page, count=1)
    return page, list(dict.fromkeys(missing))


def _ordinal(n: str, lang: str) -> str | None:
    """A lone French ordinal (table cell "129e") has no word to translate."""
    if lang == "en":
        return n + ordinal_suffix(n)
    return {"zh": f"第{n}", "ru": f"{n}-е"}.get(lang)


def _set_lang(tag: str, lang: str) -> str:
    if re.search(r'\slang="[^"]*"', tag):
        return re.sub(r'\slang="[^"]*"', f' lang="{lang}"', tag, count=1)
    return tag[:5] + f' lang="{lang}"' + tag[5:]
