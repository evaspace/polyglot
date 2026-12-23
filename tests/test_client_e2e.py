"""client.js in a real headless Chromium (Playwright's build, already on the host)."""
import asyncio
import glob
from pathlib import Path

import pytest
from aiohttp import web

from polyglot.proxy import make_app
from polyglot.sites import Sites
from polyglot.store import Store

CHROME = sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell")))
DYN = ('<html lang="fr"><body><p>Statique</p><div id="x"></div><code>Bonjour</code><script>'
       'setTimeout(function(){document.getElementById("x").innerHTML="<p> Bonjour </p><p>Inconnu</p>"},500)'
       '</script></body></html>')


@pytest.mark.skipif(not CHROME, reason="no headless chromium")
async def test_dynamic_text_translated(aiohttp_server, tmp_path):
    async def page(request):
        return web.Response(text=DYN, content_type="text/html")
    up = web.Application()
    up.router.add_get("/dyn", page)
    upstream = await aiohttp_server(up)

    store = Store(str(tmp_path / "db"), str(tmp_path / "o"), str(tmp_path / "g"))
    store.save("en", {"Bonjour": "Hello", "Statique": "Static"})
    (tmp_path / "s.toml").write_text('["127.0.0.1"]\nsource = "fr"\n')
    app = make_app(store, Sites(str(tmp_path / "s.toml")), ["en"],
                   base_url=lambda h: str(upstream.make_url("")).rstrip("/"))
    proxy = await aiohttp_server(app)

    proc = await asyncio.create_subprocess_exec(
        CHROME[-1], "--no-sandbox", "--disable-gpu", "--virtual-time-budget=4000", "--dump-dom",
        str(proxy.make_url("/en/dyn")), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    dom = (await asyncio.wait_for(proc.communicate(), 30))[0].decode()
    assert "<p>Static</p>" in dom            # server side
    assert "<p> Hello </p>" in dom           # client side, whitespace kept
    assert "<code>Bonjour</code>" in dom     # never-translate element
    assert store.pending("en", 9) == ["Inconnu"]


MATH = r'<span><span class="katex"><annotation>%s</annotation></span></span>'
KATEX = ('<html lang="fr"><body><p id="x"></p><p id="y">Déjà $b$ puis $a$ fait.</p><p id="z"></p><script>'
         'setTimeout(function(){document.getElementById("x").innerHTML=`Soit ' + MATH % "x" + ' donné, ' + MATH % "x^2"
         + ' aussi.`;document.getElementById("y").innerHTML=`Done ' + MATH % "a" + ' then ' + MATH % "b" + '.`;'
         'document.getElementById("z").innerHTML=`Absent ' + MATH % "c" + ' ici`},500)</script></body></html>')


@pytest.mark.skipif(not CHROME, reason="no headless chromium")
async def test_sentence_cut_by_katex_is_translated_whole(aiohttp_server, tmp_path):
    async def page(request):
        return web.Response(text=KATEX, content_type="text/html")
    up = web.Application()
    up.router.add_get("/k", page)
    upstream = await aiohttp_server(up)
    store = Store(str(tmp_path / "db"), str(tmp_path / "o"), str(tmp_path / "g"))
    store.save("en", {"Soit": "Either", "Soit {0} donné, {1} aussi.": "{1} and {0} given.",
                      "Déjà {0} puis {1} fait.": "Done {1} then {0}."})
    (tmp_path / "s.toml").write_text('["127.0.0.1"]\nsource = "fr"\n')
    proxy = await aiohttp_server(make_app(store, Sites(str(tmp_path / "s.toml")), ["en"],
                                          base_url=lambda h: str(upstream.make_url("")).rstrip("/")))
    proc = await asyncio.create_subprocess_exec(
        CHROME[-1], "--no-sandbox", "--disable-gpu", "--virtual-time-budget=4000", "--dump-dom",
        str(proxy.make_url("/en/k")), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    dom = (await asyncio.wait_for(proc.communicate(), 30))[0].decode()
    assert f'<p id="x">{MATH % "x^2"} and {MATH % "x"} given.</p>' in dom
    assert f'<p id="y">Done {MATH % "a"} then {MATH % "b"}.</p>' in dom
    assert f'<p id="z">Absent {MATH % "c"} ici</p>' in dom
    assert store.pending("en", 9) == ["Absent {0} ici"]
