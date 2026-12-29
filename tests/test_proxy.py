import hashlib
import os

import pytest
from aiohttp import web

from polyglot.proxy import make_app
from polyglot.sites import Sites
from polyglot.store import Store

HOST = "test.pierref.eu"
BLOB = os.urandom(1 << 20)
PAGE = ('<!doctype html><html lang="fr"><head><title>Accueil</title>'
        '<link rel="canonical" href="https://test.pierref.eu/page"></head>'
        '<body><p>Bonjour</p><a href="/a">Lien</a><img src="/i.png" alt="Image"></body></html>')


@pytest.fixture
async def upstream(aiohttp_server):
    seen = []

    async def page(request):
        seen.append(dict(request.headers))
        return web.Response(text=PAGE, content_type="text/html", headers={"ETag": "x"})

    async def login(request):
        assert (await request.post())["user"] == "bob"
        r = web.HTTPFound("/dashboard")
        r.set_cookie("session", "s1")
        r.set_cookie("other", "o1")
        raise r

    async def blob(request):
        return web.Response(body=BLOB, content_type="application/octet-stream")

    async def boom(request):
        return web.Response(text="<p>Bonjour</p>", content_type="text/html")

    async def ws(request):
        sock = web.WebSocketResponse()
        await sock.prepare(request)
        async for msg in sock:
            await sock.send_str("echo:" + msg.data)
        return sock

    app = web.Application()
    app.router.add_get("/page", page)
    app.router.add_get("/", page)
    app.router.add_post("/login", login)
    app.router.add_get("/file.bin", blob)
    app.router.add_get("/boom", boom)
    app.router.add_get("/ws", ws)
    server = await aiohttp_server(app)
    server.seen = seen
    return server


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "db"), str(tmp_path / "o"), str(tmp_path / "g"))
    s.save("en", {"Bonjour": "Hello", "Accueil": "Home", "Image": "Picture"})
    return s


@pytest.fixture
async def client(aiohttp_client, upstream, store, tmp_path):
    toml = tmp_path / "sites.toml"
    toml.write_text(f'["{HOST}"]\nsource = "fr"\nexclude = ["/admin"]\nprivate_cookies = ["session"]\n')
    app = make_app(store, Sites(str(toml)), ["en", "zh", "ru"],
                   base_url=lambda host: str(upstream.make_url("")).rstrip("/"), worker=None)
    c = await aiohttp_client(app)
    c.store, c.upstream = store, upstream
    return c


def get(client, path, **kw):
    headers = {"Host": HOST, **kw.pop("headers", {})}
    return client.get(path, headers=headers, allow_redirects=False, **kw)


async def test_html_translated_and_lang_set(client):
    r = await get(client, "/en/page")
    body = await r.text()
    assert r.status == 200 and r.headers["Content-Language"] == "en"
    assert '<html lang="en">' in body and "<p>Hello</p>" in body and 'alt="Picture"' in body
    assert 'href="/en/a"' in body and 'src="/i.png"' in body
    assert '<link rel="canonical" href="https://test.pierref.eu/en/page">' in body
    assert 'hreflang="zh" href="https://test.pierref.eu/zh/page"' in body
    assert 'hreflang="fr" href="https://test.pierref.eu/page"' in body
    assert '<script src="/_polyglot/client.js" defer></script></body>' in body
    assert "ETag" not in r.headers and "lang=en" in r.headers["Set-Cookie"]
    assert client.upstream.seen[-1]["X-Polyglot"] == "1"
    assert client.upstream.seen[-1]["Accept-Encoding"] == "identity"


async def test_missing_strings_queued(client):
    await get(client, "/zh/page")
    assert set(client.store.pending("zh", 10)) == {"Accueil", "Bonjour", "Lien", "Image"}


async def test_private_cookie_never_queues(client):
    await get(client, "/zh/page", headers={"Cookie": "session=abc"})
    await get(client, "/ru/page", headers={"Authorization": "Bearer x"})
    assert client.store.pending("zh", 10) == [] and client.store.pending("ru", 10) == []


async def test_post_and_redirect_keep_prefix(client):
    r = await client.post("/en/login", data={"user": "bob"}, headers={"Host": HOST}, allow_redirects=False)
    assert r.status == 302 and r.headers["Location"] == "/en/dashboard"
    assert len(r.headers.getall("Set-Cookie")) >= 2


async def test_non_html_streams_unchanged(client):
    r = await get(client, "/en/file.bin")
    assert hashlib.sha256(await r.read()).digest() == hashlib.sha256(BLOB).digest()


async def test_websocket_upgrade_passthrough(client):
    async with client.ws_connect("/en/ws", headers={"Host": HOST}) as ws:
        await ws.send_str("hi")
        assert (await ws.receive()).data == "echo:hi"


async def test_excluded_path_redirects_to_source(client):
    r = await get(client, "/en/admin/x?y=1")
    assert r.status == 302 and r.headers["Location"] == "/admin/x?y=1"


async def test_source_language_prefix_redirects_and_sets_cookie(client):
    r = await get(client, "/fr/page")
    assert r.status == 302 and r.headers["Location"] == "/page" and "lang=fr" in r.headers["Set-Cookie"]


async def test_unknown_host_redirects(client):
    r = await client.get("/en/page", headers={"Host": "other.example"}, allow_redirects=False)
    assert r.status == 302 and r.headers["Location"] == "/page"


async def test_transform_error_serves_source(client, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr("polyglot.proxy.translate", broken)
    r = await get(client, "/en/boom")
    assert r.status == 200 and "<p>Bonjour</p>" in await r.text()


async def test_loop_guard(client):
    r = await get(client, "/en/page", headers={"X-Polyglot": "1"})
    assert r.status == 508


async def test_root_path(client):
    r = await get(client, "/en/")
    assert r.status == 200 and "<p>Hello</p>" in await r.text()
    r = await get(client, "/en")
    assert r.status == 200


async def test_lookup_endpoint(client):
    r = await client.post("/_polyglot/lookup", json={"lang": "en", "texts": ["Bonjour", "Hello", "Nouveau texte"]},
                          headers={"Host": HOST})
    assert (await r.json()) == {"translations": ["Hello", None, None]}
    assert client.store.pending("en", 10) == ["Nouveau texte"]  # "Hello" is already a translation


async def test_status(client):
    r = await client.get("/_polyglot/status", headers={"Host": HOST})
    assert (await r.json())["store"]["en"]["translated"] == 3


async def test_sitemap_expands_languages(aiohttp_client, aiohttp_server, store, tmp_path):
    xml = ('<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
           '<url><loc>https://test.pierref.eu/</loc></url><url><loc>https://test.pierref.eu/a</loc></url></urlset>')

    async def sitemap(request):  # like Caddy `encode gzip`: compress whenever the client allows it
        if "gzip" in request.headers.get("Accept-Encoding", ""):
            import gzip
            return web.Response(body=gzip.compress(xml.encode()), content_type="application/xml",
                                headers={"Content-Encoding": "gzip"})
        return web.Response(text=xml, content_type="application/xml")
    up = web.Application()
    up.router.add_get("/sitemap.xml", sitemap)
    upstream = await aiohttp_server(up)
    (tmp_path / "s.toml").write_text(f'["{HOST}"]\nsource = "fr"\n')
    app = make_app(store, Sites(str(tmp_path / "s.toml")), ["en", "zh", "ru"],
                   base_url=lambda h: str(upstream.make_url("")).rstrip("/"))
    c = await aiohttp_client(app)
    r = await c.get("/_polyglot/sitemap.xml", headers={"Host": HOST})
    body = await r.text()
    assert r.status == 200 and body.count("<url>") == 8
    assert "<loc>https://test.pierref.eu/zh/a</loc>" in body and "<loc>https://test.pierref.eu/</loc>" in body
    assert body.count('hreflang="ru" href="https://test.pierref.eu/ru/a"') == 4


async def test_sitemap_index_points_at_expanded_children(aiohttp_client, aiohttp_server, store, tmp_path):
    index = ('<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
             '<sitemap><loc>https://test.pierref.eu/sitemap-a.xml</loc></sitemap>'
             '<sitemap><loc>https://other.example/x.xml</loc></sitemap></sitemapindex>')
    child = '<urlset><url><loc>https://test.pierref.eu/p</loc></url></urlset>'
    def serve(xml):
        async def handler(request):
            return web.Response(text=xml, content_type="application/xml")
        return handler
    up = web.Application()
    up.router.add_get("/sitemap.xml", serve(index))
    up.router.add_get("/sitemap-a.xml", serve(child))
    upstream = await aiohttp_server(up)
    (tmp_path / "s.toml").write_text(f'["{HOST}"]\nsource = "fr"\n')
    app = make_app(store, Sites(str(tmp_path / "s.toml")), ["en", "zh", "ru"],
                   base_url=lambda h: str(upstream.make_url("")).rstrip("/"))
    c = await aiohttp_client(app)
    body = await (await c.get("/_polyglot/sitemap.xml", headers={"Host": HOST})).text()
    assert "<sitemapindex" in body and body.count("<sitemap>") == 1
    assert "https://test.pierref.eu/sitemap-i18n.xml?src=/sitemap-a.xml" in body
    body = await (await c.get("/_polyglot/sitemap.xml?src=/sitemap-a.xml", headers={"Host": HOST})).text()
    assert body.count("<url>") == 4 and "https://test.pierref.eu/ru/p" in body
    assert (await c.get("/_polyglot/sitemap.xml?src=/../etc/passwd", headers={"Host": HOST})).status == 404


async def test_sitemap_keeps_excluded_paths_untranslated(aiohttp_client, aiohttp_server, store, tmp_path):
    xml = ('<urlset><url><loc>https://test.pierref.eu/a</loc></url>'
           '<url><loc>https://test.pierref.eu/blog/x</loc></url></urlset>')

    async def sitemap(request):
        return web.Response(text=xml, content_type="application/xml")
    up = web.Application()
    up.router.add_get("/sitemap.xml", sitemap)
    upstream = await aiohttp_server(up)
    (tmp_path / "s.toml").write_text(f'["{HOST}"]\nsource = "en"\nexclude = ["/blog"]\n')
    app = make_app(store, Sites(str(tmp_path / "s.toml")), ["fr", "zh", "ru", "en"],
                   base_url=lambda h: str(upstream.make_url("")).rstrip("/"))
    c = await aiohttp_client(app)
    body = await (await c.get("/_polyglot/sitemap.xml", headers={"Host": HOST})).text()
    assert body.count("<url>") == 5 and "/zh/blog" not in body and "<loc>https://test.pierref.eu/fr/a</loc>" in body


async def test_upstream_cookies_never_replayed_to_other_visitors(aiohttp_client, upstream, store, tmp_path):
    # A login through the proxy must not leak its session to the next visitor.
    # Upstream by host name: aiohttp's cookie jar ignores cookies from bare IPs.
    toml = tmp_path / "sites.toml"
    toml.write_text(f'["{HOST}"]\nsource = "fr"\n')
    app = make_app(store, Sites(str(toml)), ["en"], base_url=lambda host: f"http://localhost:{upstream.port}")
    client = await aiohttp_client(app)
    client.upstream = upstream
    await client.post("/en/login", data={"user": "bob"}, headers={"Host": HOST}, allow_redirects=False)
    client.session.cookie_jar.clear()  # another visitor, no cookies
    await get(client, "/en/page")
    assert "Cookie" not in client.upstream.seen[-1]


async def test_public_path_queues_even_when_logged_in(aiohttp_client, upstream, store, tmp_path):
    toml = tmp_path / "public.toml"
    toml.write_text(f'["{HOST}"]\nsource = "fr"\nprivate_cookies = ["session"]\npublic_paths = ["/", "/page"]\n')
    app = make_app(store, Sites(str(toml)), ["en", "zh"],
                   base_url=lambda host: str(upstream.make_url("")).rstrip("/"), worker=None)
    client = await aiohttp_client(app)
    headers = {"Host": HOST, "Cookie": "session=abc"}
    await client.get("/zh/boom", headers=headers)
    assert store.pending("zh", 10) == []
    await client.get("/zh/page?n=2", headers=headers)
    assert "Accueil" in store.pending("zh", 10)
    for path, queued in (("/compte", False), ("/page/3?n=1", True)):
        await client.post("/_polyglot/lookup", json={"lang": "zh", "texts": ["Texte " + path], "path": path}, headers=headers)
        assert any(k.startswith("Texte " + path[:5]) for k in store.pending("zh", 10)) is queued


async def test_one_site_without_configuration(aiohttp_client, upstream, store):
    from polyglot.proxy import add_fallback
    from polyglot.sites import OneSite
    base = str(upstream.make_url("")).rstrip("/")
    app = make_app(store, OneSite("fr"), ["en", "de"], base_url=lambda host: base)
    add_fallback(app, base, "en")
    c = await aiohttp_client(app)
    r = await c.get("/en/page")
    assert r.status == 200 and "<p>Hello</p>" in await r.text()
    assert (await c.get("/", allow_redirects=False)).headers["Location"] == "/en/"
    assert (await c.get("/i.png?v=1", allow_redirects=False)).headers["Location"] == base + "/i.png?v=1"
    assert (await c.get("/_polyglot/client.js")).status == 200
