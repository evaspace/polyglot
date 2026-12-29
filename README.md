# polyglot

A reverse proxy that serves existing websites in other languages without touching them.
Write a site in French: `/en/…`, `/zh/…`, `/ru/…` appear automatically, with links, redirects, `lang`, canonical,
`hreflang` and sitemaps fixed for each language. Translations come from free engines (no API key) and are stored,
so each string is translated once.

<img src="docs/sample.png" width="820" alt="The home page of fusee.pierref.eu in French on the left, and the same page served by polyglot at /zh/ on the right: title, paragraph, buttons, menu and photo credit in Chinese, layout and photo unchanged, the EN language link left as is">

## Try it on any site

One command, no account and no configuration, with [uv](https://docs.astral.sh/uv/):

```bash
uvx --from git+https://github.com/evaspace/polyglot polyglot https://example.com --source en --langs fr,es,de
```

Open http://localhost:8090/fr/. The first view of a page waits up to 3 seconds for its translation. This is a preview on your
computer: images and scripts come from the original site, and links written with the full address of the site leave the
preview. The languages are two-letter codes. The texts of the pages you open are sent to the translation engines below.

## Put it in front of your sites

It runs in front of the 20 or so sites of [pierref.eu](https://pierref.eu), by [Morgan Pierrefeu](https://morgan.pierref.eu).
The documentation below describes that setup (Caddy, Docker Compose); for your own sites, list them in `sites.toml`,
run `python -m polyglot.proxy` (port 8090, languages in `POLYGLOT_LANGS`, `POLYGLOT_ROOT` = this folder) and send `/en/*`, `/zh/*`, `/ru/*` to it
from your web server, as the Caddy snippet [docs/Caddyfile.i18n](docs/Caddyfile.i18n) does (it also redirects first visits to the browser language).

## How it works

```
visitor -> Caddy -> /en/page -> polyglot -> https://<host>/page (back through Caddy, header X-Polyglot: 1) -> app
                                    |
                     translate HTML from the dictionary (SQLite), fix links/redirects/lang/canonical/hreflang
```

- **Never breaks, waits 3 s at most.** A string not yet in the dictionary is queued and translated while the visitor
  waits (`Worker.now`, first engine only, 4 visitors at once). Past 3 s, or while the engine backs off, it is shown in
  French and the background worker translates the queue in batches for the next visit. JSON, images, files, streams and WebSockets
  pass through byte for byte. If the transform fails, the original page is served.
- **Not translated:** `script, style, code, pre, kbd, samp, textarea` content, `svg, math, noscript`, elements with
  `translate="no"` or class `notranslate`, input values (except submit/button), and every term in `glossary.txt`.
- **Numbers** are replaced by `{0}`, `{1}`… in dictionary keys, so "Né 1 234 fois en 1990" and "Né 56 fois en 2001"
  share one translation.
- **LaTeX** (`$…$`, `$$…$$`, `\(…\)`, `\[…\]`) is one placeholder too: the engine never sees a formula. Text inside a
  formula (`\text{si}`) therefore stays in the source language. When KaTeX cuts a sentence around its formulas,
  `client.js` puts the sentence back together, translates it whole and moves the rendered formulas to their new place.
- **Names:** `names` in `sites.toml` is a regex on the path (tonprenom: `/prenom/marie/`, `/#marie`). The name the page
  is about also becomes a placeholder: "Marie dans le monde" and "Pierre dans le monde" share one translation, and the
  name is never translated. Links whose whole text is the name of their URL get `translate="no"`.
- **Links stay in the language:** also inside `translate="no"` elements, with a `<base href="/">`, and for links added
  by scripts (`client.js`). A script that navigates by itself (`location.href`) must add the prefix.
- **JS-rendered text:** `/_polyglot/client.js` (injected in translated pages) watches the DOM and asks
  `/_polyglot/lookup` for text added after load.
- **Visitors:** Caddy redirects (302) a first visit to the browser language (`Accept-Language`) unless a `lang`
  cookie exists. French browsers and bots (no `Accept-Language`) keep the French page. Visiting any `/xx/` URL sets
  the cookie; `/fr/page` redirects to `/page` and sets `lang=fr`.
- **SEO:** translated pages get `lang`, a self canonical and `hreflang` links (source language and `x-default`
  included); source pages get the same alternates in a `Link` header. `/sitemap-i18n.xml` expands the site's
  `/sitemap.xml` to every language (a sitemap index becomes an index of expanded children, `?src=/child.xml`;
  excluded paths stay untranslated) and is listed in robots.txt. HTML `hreflang` on the source pages themselves is
  not added: Google treats the `Link` header and the sitemap as equivalent, and it would mean editing 20 apps.
- **Privacy:** strings are sent to the translator only from anonymous GET requests (no `Authorization`, none of the
  site's `private_cookies`), max 500 characters, never strings with an email or phone number.
  Exception: `public_paths` in `sites.toml` lists the pages of a site that need a login but show only site content
  (epitadoomscrolling exercises); their strings are sent even when logged in. Before adding a path, mark every username
  or personal text on it `translate="no"`. `/` matches the home page only, `/x` matches `/x` and `/x/…`.

## Translation engine (free, 0 €)

Three free engines, no API key, no account, no billing, tried in this order: `clients5.google.com` (batched),
`translate.googleapis.com` gtx, and the public MyMemory API (`api.mymemory.translated.net`, about 5000 characters per
day per IP without an account). Google can rate-limit the server IP (HTTP 429); the worker then fails over to the next
engine and backs off the failing one (60 s, doubling, max 1 h). Pending strings stay queued and are retried.
`https://<site>/_polyglot/status` shows per-engine backoff and `pending_by_site` (strings still waiting, per site and
language). If the queue never drains, add a self-hosted LibreTranslate engine (free, about 1.5 GB RAM) in `engine.py`.
Not used on purpose: Microsoft Edge's translate token endpoint (unofficial auth scraping).

## Enable a site

1. `tools/check_sites.sh snapshot HOST` (saves the French page before the change)
2. Add the host to `sites.toml` (`source`, `exclude`, `private_cookies`, `queue`)
3. Add `import i18n` to its block in `/opt/pierref/Caddyfile` (back it up first), then
   `docker exec caddy_server caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile` and `caddy reload`
4. `tools/check_sites.sh check HOST` must print `OK HOST`

**Kill switch:** remove `import i18n` from the site block and reload Caddy. Nothing else changes.
Never enable: jeudi (private), suitme (basic auth), salepute, bot, mcp.

## Fix a translation

Edit `overrides/<lang>.json` (`{"French source text": "translation"}`, numbers as `{0}`). It wins over everything
and is reloaded automatically. Add never-translate terms to `glossary.txt`. Both are in git.
A glossary line starting with `@` is a proper noun: kept verbatim inside longer sentences too (replaced by a
placeholder before the engine sees it). Plain lines only match a whole text node.

Check what is still in French on the translated pages: `.venv/bin/python tools/check_french.py [HOST…] --pages N`
(reads each sitemap; exit 1 if French text is found). Texts over 480 characters are translated sentence by sentence
(each sentence is a key; the paragraph switches once all are known). Pages nobody visited yet (blog articles):
`.venv/bin/python tools/warm.py [HOST…] --prefix /blog/` requests every translated version once, 1 per second.

Pages behind a login cannot be warmed: `.venv/bin/python tools/seed_json.py HOST FILE.json…` queues every text of JSON
files (HTML as shown on the pages), after new content for instance. The worker translates about 1000 strings per minute.

## Develop and deploy

- Tests: `.venv/bin/pytest -q` (includes a headless Chromium test of `client.js`)
- Engines by hand: `.venv/bin/python -m polyglot.engine fr ru "Bonjour"`
- Deploy: `cd /opt/pierref && docker compose up -d --build polyglot` (`sites.toml`, `glossary.txt`, `overrides/` are
  mounted read-only and reloaded live; `data/polyglot.db` holds translations and the queue)
- Plan and design decisions: `docs/plans/2026-11-13-polyglot.md`

## Enabled sites

| Site | Since | Notes |
|---|---|---|
| fusee, penforge, fluide, tonprenom | 2026-11-13 | static |
| creepita, humanizator, musicator, focusator, streetsrace, matchshot, sharator, lbcstudio, auriga2google, epitadoomscrolling, cwl, dodomailator, mailer | 2026-11-13 | Flask/FastAPI, Flask-Login cookies private; auriga2google also excludes `/auth` (OAuth) |
| larchitect, mapsator, pepexator | 2026-11-14 | written in English: `source = "en"`, Caddy `import i18n_en` (versions `/fr/`, `/zh/`, `/ru/`; French browsers redirected to `/fr/`). Their French `/blog` is excluded. |

Not yet:
- **opticars**: has its own French/English system (`session['lang']`, `/fr/blog` routes). A visitor whose session is in
  English would send English text to polyglot as if it were French. Decide first: force French upstream for polyglot
  requests, or keep opticars' native English and use polyglot for zh/ru only.
- **morgan** (pierref.eu): still uses its in-app translation (`morgan/i18n.py`). Migrate per plan Task 8.4.
- **Blogs**: `/en/blog/…` already works through the proxy (lazy, only visited pages are queued); the first-visit
  redirect skips `/blog*` on purpose.
- Sites whose source is English: use `import i18n_en` instead of `import i18n` and `source = "en"` in sites.toml.
  After switching a site's source, delete its old machine translations (they were made from the wrong language).
