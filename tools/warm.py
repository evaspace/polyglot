"""Queue the strings of pages nobody has visited yet in /en/, /zh/ or /ru/ (blog articles mostly).

Usage: .venv/bin/python tools/warm.py [HOST...] [--prefix /blog/] [--delay 1]
For each French-source host of sites.toml (excluded paths skipped), reads the links of https://HOST<prefix> and
requests every translated version once. The worker translates the queue afterwards, at its own pace.
"""
import argparse
import re
import time
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "polyglot-warm/1.0", "Accept-Language": "fr"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("hosts", nargs="*")
    ap.add_argument("--prefix", default="/blog/")
    ap.add_argument("--delay", type=float, default=1.0)
    args = ap.parse_args()
    sites = tomllib.loads((ROOT / "sites.toml").read_text(encoding="utf-8"))
    for host in args.hosts or list(sites):
        conf = sites.get(host, {})
        if conf.get("source", "fr") != "fr" or any(args.prefix.startswith(x) for x in conf.get("exclude", [])):
            continue
        try:
            index = get(f"https://{host}{args.prefix}")
        except Exception as exc:  # noqa: BLE001 - report and continue with the next site
            print(host, "index unreadable:", exc)
            continue
        links = re.findall(r'href="(?:https://' + re.escape(host) + r')?(' + re.escape(args.prefix) + r'[^"#?]*)"', index)
        paths = list(dict.fromkeys([args.prefix] + links))
        ok = 0
        for path in paths:
            for lang in ("en", "zh", "ru"):
                try:
                    get(f"https://{host}/{lang}{path}")
                    ok += 1
                except Exception as exc:  # noqa: BLE001
                    print(host, lang, path, exc)
                time.sleep(args.delay)
        print(f"{host}: {len(paths)} pages, {ok} translated versions requested")


if __name__ == "__main__":
    main()
