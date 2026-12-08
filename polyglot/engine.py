"""Machine translation engines. All free, no key, no billing.

shortcut: the two Google ones are unofficial web endpoints and can rate-limit the server IP (429); MyMemory is a
small daily quota. The worker fails over between them in order and backs off; a self-hosted LibreTranslate engine
can be added the same way."""
import aiohttp

CODES = {"zh": "zh-CN"}
UA = {"User-Agent": "Mozilla/5.0"}


class RateLimited(Exception):
    pass


class _Base:
    name = "base"

    def __init__(self):
        self._session = None

    async def session(self):
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(headers=UA, timeout=aiohttp.ClientTimeout(total=30))
        return self._session

    @staticmethod
    def _check(resp):
        if resp.status in (429, 503):
            raise RateLimited(resp.status)
        resp.raise_for_status()


class Clients5Engine(_Base):
    """Batched: many q= in one POST, one translation per q."""
    name = "google-clients5"
    URL = "https://clients5.google.com/translate_a/t"

    async def translate(self, texts: list[str], lang: str, source: str) -> list[str]:
        s = await self.session()
        params = {"client": "dict-chrome-ex", "sl": source, "tl": CODES.get(lang, lang)}
        async with s.post(self.URL, params=params, data=[("q", t) for t in texts]) as r:
            self._check(r)
            data = await r.json(content_type=None)
        out = [d[0] if isinstance(d, list) else d for d in data]
        if len(out) != len(texts):
            raise ValueError(f"{self.name}: {len(out)} results for {len(texts)} texts")
        return out


class GtxEngine(_Base):
    """One request per text."""
    name = "google-gtx"
    URL = "https://translate.googleapis.com/translate_a/single"

    async def translate(self, texts: list[str], lang: str, source: str) -> list[str]:
        s, out = await self.session(), []
        for t in texts:
            params = {"client": "gtx", "dt": "t", "sl": source, "tl": CODES.get(lang, lang), "q": t}
            async with s.get(self.URL, params=params) as r:
                self._check(r)
                data = await r.json(content_type=None)
            out.append("".join(seg[0] for seg in data[0] if seg[0]))
        return out


class MyMemoryEngine(_Base):
    """Third fallback, not Google: the public MyMemory API (free, no key, no account).
    shortcut: anonymous quota is about 5000 characters per day per IP; enough to drain a small backlog
    while Google is rate-limited, not for a full site."""
    name = "mymemory"
    URL = "https://api.mymemory.translated.net/get"

    async def translate(self, texts: list[str], lang: str, source: str) -> list[str]:
        s, out = await self.session(), []
        for t in texts:
            params = {"q": t, "langpair": f"{source}|{CODES.get(lang, lang)}"}
            async with s.get(self.URL, params=params) as r:
                self._check(r)
                data = await r.json(content_type=None)
            if data.get("quotaFinished") or data.get("responseStatus") in (403, 429):
                raise RateLimited(data.get("responseStatus"))
            text = (data.get("responseData") or {}).get("translatedText") or ""
            # its shared memory sometimes echoes the source: treat as untranslated so the worker drops it
            out.append("" if text.strip() == t.strip() and len(t) > 3 else text)
        return out


ENGINES = (Clients5Engine, GtxEngine, MyMemoryEngine)


if __name__ == "__main__":  # manual check: python -m polyglot.engine fr en "Bonjour"
    import asyncio
    import sys

    async def main():
        for e in (cls() for cls in ENGINES):
            try:
                print(e.name, await e.translate(sys.argv[3:], sys.argv[2], sys.argv[1]))
            except Exception as exc:  # noqa: BLE001 - manual tool, show any failure
                print(e.name, "FAILED", repr(exc))
            await (await e.session()).close()

    asyncio.run(main())
