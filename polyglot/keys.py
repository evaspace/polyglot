"""Dictionary keys: one key per sentence shape, numbers (and the page's own name) replaced by {0}, {1}…"""
import html
import re
import unicodedata

MATH = re.compile(r"\$\$.+?\$\$|(?<![\w$\\])\$(?=\S)[^$]*?[^\s$\\]\$|\\\(.+?\\\)|\\\[.+?\\\]", re.S)
_NUM = re.compile(MATH.pattern + r"|\d[\d\s.,]*\d|\d", re.S)
_PH = re.compile(r"\{(\d+)\}")
_TH = re.compile(r"\b(\d+)(?:st|nd|rd|th)\b")  # "{0}th year" with 2: "2nd year"


# French words that are also somebody's name: never taken for the page's name.
_COMMON = set("""a au aux ce ces de des du elle en est et france ici il je la le les ma mes mon non ou oui par pas plus
pour prenom sa sans ses si son sur ta tes toi ton tu un une""".split())


def _fold(text: str) -> str:
    """Lower case without accents, one character out per character in."""
    return "".join(unicodedata.normalize("NFD", c)[0].lower()[:1] for c in text)


def _spans(text: str, name: str):
    """Positions of the name (a slug: "jean-pierre") in text, accents ignored, upper-case initial only."""
    if name in _COMMON:
        return
    pattern = re.compile(r"(?<![^\W_])" + r"[\W_]".join(map(re.escape, name.split("-"))) + r"(?![^\W_])")
    for m in pattern.finditer(_fold(text)):
        if text[m.start()].isupper():
            yield m.span()


def is_name(text: str, name: str) -> bool:
    """True if text is the name of this slug and nothing else."""
    return any(span == (0, len(text)) for span in _spans(text, name))


def normalise(text: str, name: str | None = None) -> tuple[str, list[str]]:
    """Unescape entities, collapse whitespace, replace LaTeX formulas, digit groups (and name) by numbered placeholders."""
    text = " ".join(html.unescape(text).split())
    numbers: list[str] = []

    def sub(m):
        numbers.append(m.group(0))
        return "{%d}" % (len(numbers) - 1)

    key, pos = "", 0
    for start, end in [*(_spans(text, name) if name else ()), (len(text), len(text))]:
        key += _NUM.sub(sub, text[pos:start])
        if start < end:
            numbers.append(text[start:end])
            key += "{%d}" % (len(numbers) - 1)
        pos = end
    return key, numbers


def denormalise(template: str, numbers: list[str]) -> str | None:
    """Put the numbers back; None if the translation lost, added or repeated a placeholder."""
    found = _PH.findall(template)
    if sorted(map(int, found)) != list(range(len(numbers))):
        return None
    return _TH.sub(lambda m: m.group(1) + ordinal_suffix(m.group(1)), _PH.sub(lambda m: numbers[int(m.group(1))], template))


def ordinal_suffix(n: str) -> str:
    return "th" if n[-2:] in ("11", "12", "13") else {"1": "st", "2": "nd", "3": "rd"}.get(n[-1], "th")


def placeholders_ok(key: str, value: str) -> bool:
    """True if value keeps exactly the placeholders of key."""
    return denormalise(value, [str(i) for i in range(len(_PH.findall(key)))]) is not None


def protect(key: str, names: list[str]) -> tuple[str, list[str]]:
    """Replace proper nouns by placeholders numbered after the key's own, so the engine cannot translate them."""
    used, n = [], len(_PH.findall(key))
    for name in names:
        pattern = re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)")
        if pattern.search(key):
            key = pattern.sub("{%d}" % (n + len(used)), key)
            used.append(name)
    return key, used


def unprotect(value: str, first: int, names: list[str], spaced: bool = True) -> str | None:
    """Put the proper nouns back; None if the engine lost one.
    spaced: the target language separates words; a name glued to a letter by the engine gets its space back
    (names are only protected at word boundaries, so the source never glues them)."""
    for i, name in enumerate(names):
        token = "{%d}" % (first + i)
        if token not in value:
            return None
        if spaced:
            value = re.sub(r"(?<=\w)" + re.escape(token), " " + token, value)
            value = re.sub(re.escape(token) + r"(?=\w)", token + " ", value)
        value = value.replace(token, name)
    return value
