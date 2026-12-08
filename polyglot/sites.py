"""Per-site config from sites.toml: source language, excluded paths, cookies that mean "logged in"."""
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Site:
    host: str
    source: str = "fr"
    exclude: tuple = ()
    private_cookies: tuple = ()
    queue: bool = True  # False: translate with what exists, never send new strings out
    names: str = ""  # regex on the path; its first group is the slug of the name the page is about

    def name_of(self, path: str) -> str | None:
        m = re.search(self.names, path) if self.names else None
        return next(filter(None, m.groups()), None) if m else None


@dataclass
class Sites:
    path: str
    _mtime: float = -1
    _sites: dict = field(default_factory=dict)

    def _load(self):
        p = Path(self.path)
        mtime = p.stat().st_mtime if p.exists() else 0
        if mtime != self._mtime:
            data = tomllib.loads(p.read_text(encoding="utf-8")) if mtime else {}
            self._sites = {h: Site(h, c.get("source", "fr"), tuple(c.get("exclude", ())),
                                   tuple(c.get("private_cookies", ())), c.get("queue", True), c.get("names", ""))
                           for h, c in data.items()}
            self._mtime = mtime
        return self._sites

    def get(self, host: str) -> Site | None:
        return self._load().get(host)

    def source_of(self, host: str) -> str:
        site = self.get(host)
        return site.source if site else "fr"
