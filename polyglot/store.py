"""Translation dictionary (SQLite) + queue of strings waiting for machine translation.

Lookup order: overrides/<lang>.json (hand fixes, in git) > database > glossary (never-translate terms)."""
import itertools
import json
import re
import sqlite3
import time
from pathlib import Path

from .keys import _PH, normalise

MAX_LEN = 500
_PRIVATE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|\+?\d[\d .-]{8,}\d")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tr (lang TEXT, key TEXT, value TEXT, origin TEXT, updated REAL, PRIMARY KEY (lang, key));
CREATE TABLE IF NOT EXISTS queue (lang TEXT, key TEXT, site TEXT, hits INTEGER, first_seen REAL, PRIMARY KEY (lang, key));
"""


def canonical(value: str) -> str:
    """The key this translation gets when a page sends it back: single spaces, placeholders in order."""
    count = itertools.count()
    return _PH.sub(lambda m: "{%d}" % next(count), " ".join(value.split()))


class Store:
    def __init__(self, path: str, overrides_dir: str, glossary_path: str):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.overrides_dir, self.glossary_path = Path(overrides_dir), Path(glossary_path)
        self._cache: dict[str, dict[str, str]] = {}
        self._values: dict[str, set] = {}
        self._over: dict[str, tuple[float, dict]] = {}
        self._gloss: tuple[float, set, list] = (-1, set(), [])

    # --- reading -------------------------------------------------------
    def _overrides(self, lang: str) -> dict:
        p = self.overrides_dir / f"{lang}.json"
        mtime = p.stat().st_mtime if p.exists() else 0
        if self._over.get(lang, (None,))[0] != mtime:
            data = json.loads(p.read_text(encoding="utf-8")) if mtime else {}
            self._over[lang] = (mtime, {k if _PH.search(k) else normalise(k)[0]: v for k, v in data.items()})
        return self._over[lang][1]

    def _load_glossary(self) -> None:
        p = self.glossary_path
        mtime = p.stat().st_mtime if p.exists() else 0
        if self._gloss[0] != mtime:
            lines = [s.strip() for s in (p.read_text(encoding="utf-8").splitlines() if mtime else [])]
            terms = {s.lstrip("@") for s in lines if s and not s.startswith("#")}
            # "@Name": a proper noun, also kept verbatim inside longer sentences (longest first)
            names = sorted({s[1:] for s in lines if s.startswith("@") and len(s) > 1}, key=len, reverse=True)
            self._gloss = (mtime, terms, names)

    def glossary(self) -> set:
        self._load_glossary()
        return self._gloss[1]

    def names(self) -> list[str]:
        self._load_glossary()
        return self._gloss[2]

    def _table(self, lang: str) -> dict:
        if lang not in self._cache:
            rows = self.db.execute("SELECT key, value FROM tr WHERE lang=?", (lang,))
            self._cache[lang] = dict(rows.fetchall())
        return self._cache[lang]

    def lookup(self, lang: str, key: str) -> str | None:
        found = self._overrides(lang).get(key) or self._table(lang).get(key)
        if found is None and key in self.glossary():
            return key
        return found

    def is_translation(self, lang: str, text: str) -> bool:
        """True if text is already a translated value (a client sending back translated text)."""
        values = self._values.get(lang)
        if values is None:
            values = self._values[lang] = {canonical(v) for v in (*self._table(lang).values(),
                                                                   *self._overrides(lang).values())}
        return text in values

    def queued(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM queue").fetchone()[0]

    # --- queue ---------------------------------------------------------
    def is_queued(self, lang: str, key: str) -> bool:
        return self.db.execute("SELECT 1 FROM queue WHERE lang=? AND key=?", (lang, key)).fetchone() is not None

    def enqueue(self, lang: str, keys: list[str], site: str) -> None:
        now = time.time()
        for k in keys:
            if len(k) > MAX_LEN or _PRIVATE.search(k) or self.lookup(lang, k) is not None:
                continue
            self.db.execute("INSERT INTO queue VALUES (?,?,?,1,?) ON CONFLICT(lang, key) DO UPDATE SET hits=hits+1",
                            (lang, k, site, now))

    def pending(self, lang: str, limit: int) -> list[str]:
        rows = self.db.execute("SELECT key FROM queue WHERE lang=? ORDER BY hits DESC, first_seen LIMIT ?", (lang, limit))
        return [r[0] for r in rows]

    def pending_rows(self, lang: str, limit: int) -> list[tuple[str, str]]:
        rows = self.db.execute("SELECT key, site FROM queue WHERE lang=? ORDER BY hits DESC, first_seen LIMIT ?",
                               (lang, limit))
        return rows.fetchall()

    def drop(self, lang: str, keys: list[str]) -> None:
        self.db.executemany("DELETE FROM queue WHERE lang=? AND key=?", [(lang, k) for k in keys])

    # --- writing -------------------------------------------------------
    def save(self, lang: str, pairs: dict[str, str], origin: str = "mt") -> None:
        now = time.time()
        guard = "" if origin == "human" else " WHERE tr.origin != 'human'"
        self.db.executemany(
            "INSERT INTO tr VALUES (?,?,?,?,?) ON CONFLICT(lang, key) DO UPDATE SET value=excluded.value, "
            "origin=excluded.origin, updated=excluded.updated" + guard,
            [(lang, k, v, origin, now) for k, v in pairs.items()])
        self.drop(lang, list(pairs))
        if lang in self._cache:  # update in place: reloading 300 000 rows per save would stall every request
            marks = ",".join("?" * len(pairs))
            rows = dict(self.db.execute(f"SELECT key, value FROM tr WHERE lang=? AND key IN ({marks})", (lang, *pairs)))
            self._cache[lang].update(rows)
            if lang in self._values:
                self._values[lang].update(map(canonical, rows.values()))

    def import_json(self, lang: str, path: str, origin: str = "human") -> int:
        """Seed from a {source: translation} file; entries whose key holds numbers are skipped."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        pairs = {}
        for k, v in data.items():
            key, nums = normalise(k)
            if not nums and v and v.strip():
                pairs[key] = " ".join(v.split())
        self.save(lang, pairs, origin)
        return len(pairs)

    def pending_by_site(self) -> dict:
        """{site: {lang: strings waiting}}: what each site still shows in the source language."""
        out: dict = {}
        for site, lang, n in self.db.execute("SELECT site, lang, COUNT(*) FROM queue GROUP BY site, lang"):
            out.setdefault(site, {})[lang] = n
        return out

    def stats(self) -> dict:
        out = {}
        for table, name in (("tr", "translated"), ("queue", "queued")):
            for lang, n in self.db.execute(f"SELECT lang, COUNT(*) FROM {table} GROUP BY lang"):
                out.setdefault(lang, {"translated": 0, "queued": 0})[name] = n
        return out
