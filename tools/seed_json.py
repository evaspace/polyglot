"""Queue the texts of JSON content files, so pages behind a login are translated before anybody opens them.

Usage: .venv/bin/python tools/seed_json.py HOST FILE.json...   (strings without a space are ids: skipped)
"""
import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from polyglot.html import translate  # noqa: E402
from polyglot.store import Store  # noqa: E402


def texts(node):
    if isinstance(node, dict):
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            yield from texts(child)
    elif isinstance(node, str) and " " in node.strip():
        yield node


def main() -> None:
    host, files = sys.argv[1], sys.argv[2:]
    source = tomllib.loads((ROOT / "sites.toml").read_text(encoding="utf-8"))[host]["source"]
    store = Store(str(ROOT / "data/polyglot.db"), str(ROOT / "overrides"), str(ROOT / "glossary.txt"))
    pages = list(dict.fromkeys(t for f in files for t in texts(json.loads(Path(f).read_text(encoding="utf-8")))))
    for lang in {"en", "zh", "ru", "fr"} - {source}:
        missing = list(dict.fromkeys(
            k for page in pages for k in translate(page, lambda key: store.lookup(lang, key), lang, None)[1]))
        store.db.execute("BEGIN")
        store.enqueue(lang, missing, host)
        store.db.execute("COMMIT")
        print(f"{host} {lang}: {len(missing)} strings to translate")


if __name__ == "__main__":
    main()
