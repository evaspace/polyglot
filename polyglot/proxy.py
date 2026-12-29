"""polyglot: translating reverse proxy.

Caddy sends /<lang>/<path> here. We fetch https://<host>/<path> back through Caddy (header X-Polyglot: 1
stops the loop), translate HTML with the shared dictionary and stream everything else unchanged.
Unknown strings are served in the source language and queued for the background worker."""
import argparse
import asyncio
import html as htmllib
import logging
import os
import re
import socket
import time
from pathlib import Path

import aiohttp
from aiohttp import web
from aiohttp.abc import AbstractResolver
from aiohttp.resolver import DefaultResolver

from .html import _WORD as WORD, protect_links, translate
from .keys import denormalise, normalise

log = logging.getLogger("polyglot")
STATIC = Path(__file__).with_name("static")
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade", "content-length", "content-encoding", "host"}
QUEUE_MAX = 50000
LOOKUP_MAX = 200
RATE = (30, 60)  # lookup requests per window (seconds) per client IP
SESSION = web.AppKey("session", aiohttp.ClientSession)
WORKER_TASK = web.AppKey("worker_task", asyncio.Task)


class CaddyResolver(AbstractResolver):
    """Resolve every *.pierref.eu to the Caddy container, so fetches never leave the server."""

    def __init__(self, target: str):
        self.target, self.default = target, DefaultResolver()

    async def resolve(self, host, port=0, family=socket.AF_INET):
        if host == "pierref.eu" or host.endswith(".pierref.eu"):
            res = await self.default.resolve(self.target, port, family)
            return [dict(r, hostname=host) for r in res]
        return await self.default.resolve(host, port, family)

    async def close(self):
        await self.default.close()


def _head(host: str, path: str, lang: str, source: str, langs: list[str]) -> str:
    base = f"https://{host}"
    links = [f'<link rel="canonical" href="{base}/{lang}{path}">',
             f'<link rel="alternate" hreflang="{source}" href="{base}{path}">',
             f'<link rel="alternate" hreflang="x-default" href="{base}{path}">']
    links += [f'<link rel="alternate" hreflang="{code}" href="{base}/{code}{path}">' for code in langs if code != source]
    return "\n".join(links) + "\n"


_CANON = re.compile(r'<link\b[^>]*\brel="(?:canonical|alternate)"[^>]*\bhreflang="[^"]*"[^>]*>\s*'
                    r'|<link\b[^>]*\bhreflang="[^"]*"[^>]*\brel="alternate"[^>]*>\s*'
                    r'|<link\b[^>]*\brel="canonical"[^>]*>\s*', re.I)


def make_app(store, sites, langs, base_url=None, worker=None, connector_factory=None) -> web.Application:
    base_url = base_url or (lambda host: f"https://{host}")
    hits: dict[str, list[float]] = {}
    app = web.Application(client_max_size=10 * 1024 ** 2)

    async def on_startup(app):
        app[SESSION] = aiohttp.ClientSession(
            connector=connector_factory() if connector_factory else None, auto_decompress=False,
            cookie_jar=aiohttp.DummyCookieJar(),  # shared by all visitors: never store upstream cookies
            timeout=aiohttp.ClientTimeout(total=60, sock_connect=10))
        if worker:
            app[WORKER_TASK] = asyncio.create_task(worker.run())

    async def on_cleanup(app):
        if WORKER_TASK in app:
            app[WORKER_TASK].cancel()
        await app[SESSION].close()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    def private(request, site, path) -> bool:
        if "Authorization" in request.headers or not site.queue:
            return True
        return any(c in request.cookies for c in site.private_cookies) and not site.is_public(path)

    def cookie(resp, lang):
        resp.set_cookie("lang", lang, max_age=31536000, path="/", samesite="Lax", secure=True)

    def fix_location(value: str, host: str, prefix: str) -> str:
        for start in ("/", f"https://{host}/"):
            if value.startswith(start) and not value.startswith("//"):
                rest = value[len(start) - 1:]
                if rest == prefix or rest.startswith(prefix + "/"):
                    return value
                return value[:len(start) - 1] + prefix + rest
        return value

    async def handle(request: web.Request):
        if "X-Polyglot" in request.headers:
            return web.Response(status=508, text="polyglot loop")
        lang, tail = request.match_info["lang"], request.match_info["tail"] or "/"
        target = tail + (f"?{request.query_string}" if request.query_string else "")
        host = request.host.split(":")[0]
        site = sites.get(host)
        if site is None or any(tail.startswith(x) for x in site.exclude):
            raise web.HTTPFound(target)
        if lang == site.source or lang not in langs:
            resp = web.HTTPFound(target)
            cookie(resp, lang)
            raise resp
        prefix = "/" + lang
        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
        headers.update({"X-Polyglot": "1", "Accept-Encoding": "identity", "X-Forwarded-Prefix": prefix})
        url = base_url(host) + target

        if request.headers.get("Upgrade", "").lower() == "websocket":
            return await _websocket(request, url, headers)

        upstream = await app[SESSION].request(request.method, url, headers=headers,
                                                data=await request.read() if request.can_read_body else None,
                                                allow_redirects=False)
        out_headers = [(k, v) for k, v in upstream.headers.items() if k.lower() not in HOP]
        out_headers = [(k, fix_location(v, host, prefix) if k.lower() == "location" else v) for k, v in out_headers]
        ctype = upstream.headers.get("Content-Type", "")
        if not ctype.startswith("text/html") or upstream.status in (204, 304) or request.method == "HEAD":
            resp = web.StreamResponse(status=upstream.status, reason=upstream.reason)
            for k, v in out_headers:
                resp.headers.add(k, v)
            await resp.prepare(request)
            async for chunk in upstream.content.iter_chunked(65536):
                await resp.write(chunk)
            await resp.write_eof()
            upstream.release()
            return resp

        raw = await upstream.read()
        upstream.release()
        charset = upstream.charset or "utf-8"
        page = raw.decode(charset, errors="replace")
        try:
            name = site.name_of(tail)
            page = protect_links(page, site.name_of) if site.names else page
            new, missing = translate(page, lambda k: store.lookup(lang, k), lang, prefix, name)
            if missing and request.method == "GET" and not private(request, site, tail) and store.queued() < QUEUE_MAX:
                store.enqueue(lang, missing, host)
                if worker:
                    await worker.now(lang, site.source, missing)
                    new, _ = translate(page, lambda k: store.lookup(lang, k), lang, prefix, name)
            new = _CANON.sub("", new)
            head = _head(host, tail, lang, site.source, langs)
            new = new.replace("</head>", head + "</head>", 1) if "</head>" in new else head + new
            script = '<script src="/_polyglot/client.js" defer></script>'
            new = new.replace("</body>", script + "</body>", 1) if "</body>" in new else new + script
            body = new.encode(charset, errors="xmlcharrefreplace")
        except Exception:  # never break a page: serve it untranslated
            log.exception("transform failed for %s%s", host, request.path)
            body = raw
        resp = web.Response(status=upstream.status, reason=upstream.reason, body=body)
        for k, v in out_headers:
            if k.lower() not in ("etag", "last-modified"):
                resp.headers.add(k, v)
        resp.headers["Content-Language"] = lang
        resp.headers["Vary"] = "Accept-Language, Cookie"
        cookie(resp, lang)
        return resp

    async def _websocket(request, url, headers):
        client = web.WebSocketResponse()
        await client.prepare(request)
        for k in ("Sec-WebSocket-Key", "Sec-WebSocket-Version", "Sec-WebSocket-Extensions"):
            headers.pop(k, None)
        async with app[SESSION].ws_connect(url.replace("http", "ws", 1), headers=headers) as up:
            async def pump(src, dst):
                async for msg in src:
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        await dst.send_str(msg.data)
                    elif msg.type == aiohttp.WSMsgType.BINARY:
                        await dst.send_bytes(msg.data)
                    else:
                        break
            tasks = [asyncio.create_task(pump(client, up)), asyncio.create_task(pump(up, client))]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await up.close()
        await client.close()
        return client

    async def lookup(request: web.Request):
        ip = request.headers.get("X-Forwarded-For", request.remote or "").split(",")[0].strip()
        now = time.time()
        recent = [t for t in hits.get(ip, []) if now - t < RATE[1]]
        if len(recent) >= RATE[0]:
            return web.json_response({"error": "rate limited"}, status=429)
        hits[ip] = recent + [now]
        data = await request.json()
        lang, texts = data.get("lang"), data.get("texts") or []
        site = sites.get(request.host.split(":")[0])
        if lang not in langs or not site or not isinstance(texts, list):
            return web.json_response({"error": "bad request"}, status=400)
        path = str(data.get("path") or "")
        name = site.name_of(path)
        pairs = [normalise(str(text), name) for text in texts[:LOOKUP_MAX]]
        missing = [k for k, _ in pairs if WORD.search(k) and store.lookup(lang, k) is None
                   and not store.is_translation(lang, k)]
        if missing and not private(request, site, path) and lang != site.source and store.queued() < QUEUE_MAX:
            store.enqueue(lang, missing, site.host)
            if worker:
                await worker.now(lang, site.source, missing)
        found = [store.lookup(lang, k) for k, _ in pairs]
        return web.json_response({"translations": [denormalise(f, n) if f is not None else None
                                                   for f, (_, n) in zip(found, pairs)]})

    async def status(request):
        return web.json_response({"store": store.stats(), "pending_by_site": store.pending_by_site(),
                                  "worker": worker.status() if worker else None})

    async def sitemap(request):
        """The site's own sitemap.xml with every URL repeated per language and hreflang alternates."""
        host = request.host.split(":")[0]
        site = sites.get(host)
        if site is None:
            raise web.HTTPNotFound()
        # identity: the shared session does not decompress (pages are passed through byte for byte)
        headers = {"X-Polyglot": "1", "Accept-Encoding": "identity"}
        src = request.query.get("src", "/sitemap.xml")
        if not re.fullmatch(r"/[\w./-]*\.xml", src) or ".." in src:
            raise web.HTTPNotFound()
        async with app[SESSION].get(base_url(host) + src, headers=headers) as r:
            if r.status != 200:
                raise web.HTTPNotFound()
            text = await r.text()
        locs = re.findall(r"<loc>\s*([^<]+?)\s*</loc>", text)
        if "<sitemapindex" in text:
            # an index: point at one expanded sitemap per child (same host only)
            # shortcut: no splitting; a child over 12 500 URLs would exceed the 50 000-URL limit once expanded
            out = ['<?xml version="1.0" encoding="UTF-8"?>',
                   '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
            for loc in locs:
                m = re.match(r"https://([^/]+)(/.*\.xml)$", htmllib.unescape(loc))
                if m and m.group(1) == host:
                    url = f"https://{host}/sitemap-i18n.xml?src={m.group(2)}"
                    out.append(f"<sitemap><loc>{htmllib.escape(url)}</loc></sitemap>")
            out.append("</sitemapindex>")
            return web.Response(text="\n".join(out), content_type="application/xml")
        codes = [site.source] + [c for c in langs if c != site.source]
        out = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">']
        for loc in locs:
            loc = htmllib.unescape(loc)
            m = re.match(r"(https?://[^/]+)(/.*)?$", loc)
            if not m or m.group(1) != f"https://{host}":
                continue
            path = m.group(2) or "/"
            if any(path.startswith(x) for x in site.exclude):  # never translated: the source URL alone
                out.append(f"<url><loc>{htmllib.escape(loc)}</loc></url>")
                continue
            urls = {c: m.group(1) + ("" if c == site.source else "/" + c) + path for c in codes}
            alts = "".join(f'<xhtml:link rel="alternate" hreflang="{c}" href="{htmllib.escape(u)}"/>'
                           for c, u in urls.items())
            out += [f"<url><loc>{htmllib.escape(u)}</loc>{alts}</url>" for u in urls.values()]
        out.append("</urlset>")
        return web.Response(text="\n".join(out), content_type="application/xml")

    async def client_js(request):
        return web.FileResponse(STATIC / "client.js", headers={"Cache-Control": "public, max-age=3600"})

    app.router.add_get("/_polyglot/status", status)
    app.router.add_get("/_polyglot/client.js", client_js)
    app.router.add_get("/_polyglot/sitemap.xml", sitemap)
    app.router.add_post("/_polyglot/lookup", lookup)
    app.router.add_route("*", r"/{lang:[a-z]{2}}{tail:(/.*)?}", handle)
    return app


def try_site(args):
    """One site, no configuration: translated pages on this computer, everything else redirected to the site."""
    from .engine import ENGINES
    from .sites import OneSite
    from .store import Store
    from .worker import Worker

    upstream = args.site.rstrip("/") if "://" in args.site else "https://" + args.site.rstrip("/")
    langs = [code for code in args.langs.split(",") if code != args.source]
    data = Path(args.data)
    data.mkdir(parents=True, exist_ok=True)
    store = Store(str(data / "polyglot.db"), str(data / "overrides"), str(data / "glossary.txt"))
    sites = OneSite(args.source)
    app = make_app(store, sites, langs, base_url=lambda host: upstream,
                   worker=Worker(store, [cls() for cls in ENGINES], langs, sites.source_of))
    add_fallback(app, upstream, langs[0])
    for code in langs:
        print(f"http://localhost:{args.port}/{code}/", flush=True)
    web.run_app(app, host="127.0.0.1", port=args.port, access_log=None, print=None)


def add_fallback(app, upstream, lang):
    async def fallback(request):
        raise web.HTTPFound(f"/{lang}/" if request.path == "/" else upstream + request.path_qs)

    app.router.add_route("*", "/{path:.*}", fallback)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="polyglot", description="Serve an existing website in other languages.")
    parser.add_argument("site", nargs="?", help="address of one site to try; without it, serve the sites of sites.toml")
    parser.add_argument("--source", default="en", help="language the site is written in (default: %(default)s)")
    parser.add_argument("--langs", default="fr,es,de", help="languages to add (default: %(default)s)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8090")))
    parser.add_argument("--data", default="polyglot-data", help="folder of the stored translations (default: %(default)s)")
    args = parser.parse_args(argv)
    if args.site:
        if not re.fullmatch(r"[a-z]{2}(,[a-z]{2})*", args.langs) or set(args.langs.split(",")) <= {args.source}:
            parser.error("--langs takes two-letter codes other than --source, for example fr,es")
        return try_site(args)
    serve(args.port)


def serve(port):
    from .engine import ENGINES
    from .sites import Sites
    from .store import Store
    from .worker import Worker

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    root = Path(os.environ.get("POLYGLOT_ROOT", Path(__file__).resolve().parent.parent))
    langs = os.environ.get("POLYGLOT_LANGS", "en,zh,ru,fr").split(",")
    store = Store(str(root / "data" / "polyglot.db"), str(root / "overrides"), str(root / "glossary.txt"))
    sites = Sites(str(root / "sites.toml"))
    worker = None
    if os.environ.get("POLYGLOT_WORKER", "1") == "1":
        worker = Worker(store, [cls() for cls in ENGINES], [code for code in langs], sites.source_of)
    caddy = os.environ.get("POLYGLOT_CADDY", "caddy_server")
    app = make_app(store, sites, langs, worker=worker,
                   connector_factory=lambda: aiohttp.TCPConnector(resolver=CaddyResolver(caddy), limit=100))
    web.run_app(app, host="0.0.0.0", port=port, access_log=None)


if __name__ == "__main__":
    main()
