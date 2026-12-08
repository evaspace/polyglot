"""Report French text still visible on translated pages (/en/, /zh/, /ru/).

Usage: .venv/bin/python tools/check_french.py [HOST...] [--pages N]
Reads each site's /sitemap.xml (first N pages, default 5), fetches every translated version and lists the text
nodes that still look French. Strings waiting in the queue show up here until the worker translates them, so run it
again after /_polyglot/status shows an empty queue. Exit code 1 if anything is found.
"""
import argparse
import html as htmllib
import re
import sys
import tomllib
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from polyglot.html import _TEXT, _segments  # noqa: E402  same text nodes the proxy translates

ROOT = Path(__file__).resolve().parent.parent
# French function words that never appear in English, Chinese or Russian text.
FRENCH = set("""le la les des du une est sont pour avec dans vous nous votre vos sur pas mais ou où
qui que quoi dont cette ces aux leur leurs être avoir fait très tout tous toute toutes comme sans chez entre
aussi même ici ainsi alors donc encore depuis après avant notre nos sa ses mon ma mes ton ta tes il elle
ils elles je tu au en et un""".split())
ACCENTS = re.compile(r"[éèêàçùûôîœ]", re.I)
WORD = re.compile(r"[^\W\d_]+")


def looks_french(text: str, glossary: set) -> bool:
    if text in glossary:
        return False
    words = [w.lower() for w in WORD.findall(text)]
    hits = sum(w in FRENCH for w in words)
    # two French function words, or one plus an accented word: one alone is often a name or a borrowed word
    return len(words) >= 3 and (hits >= 2 or (hits >= 1 and bool(ACCENTS.search(text))))


def visible_texts(page: str):
    body = "<body" + page.split("<body", 1)[-1]
    for translatable, piece in _segments(body):
        if translatable:
            for m in _TEXT.finditer(piece):
                text = " ".join(htmllib.unescape(m.group(1)).split())
                if text:
                    yield text


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "polyglot-check/1.0", "Accept-Language": "fr"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("hosts", nargs="*")
    ap.add_argument("--pages", type=int, default=5)
    args = ap.parse_args()
    sites = tomllib.loads((ROOT / "sites.toml").read_text(encoding="utf-8"))
    glossary = {s.strip().lstrip("@") for s in (ROOT / "glossary.txt").read_text(encoding="utf-8").splitlines()}
    found = 0
    for host in args.hosts or list(sites):
        if sites.get(host, {}).get("source", "fr") != "fr":
            continue
        try:
            locs = re.findall(r"<loc>\s*https://[^/<]+(/[^<]*?)\s*</loc>", fetch(f"https://{host}/sitemap.xml"))
        except Exception as exc:  # noqa: BLE001 - report and move on to the next site
            print(f"{host}: sitemap unreadable ({exc})")
            continue
        paths = list(dict.fromkeys(["/"] + [htmllib.unescape(p) for p in locs if not p.endswith(".xml")]))[: args.pages]
        site_hits = 0
        for lang in ("en", "zh", "ru"):
            for path in paths:
                try:
                    page = fetch(f"https://{host}/{lang}{path}")
                except Exception as exc:  # noqa: BLE001
                    print(f"{host}/{lang}{path}: {exc}")
                    continue
                bad = [t for t in visible_texts(page) if looks_french(t, glossary)]
                if bad:
                    site_hits += len(bad)
                    print(f"{host}/{lang}{path}: {len(bad)} French string(s), e.g. {bad[0][:90]!r}")
        print(f"{'OK  ' if not site_hits else 'FR  '}{host} ({len(paths)} pages x 3 languages)")
        found += site_hits
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
