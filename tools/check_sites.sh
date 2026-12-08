#!/usr/bin/env bash
# Check that polyglot serves a site without breaking it.
#   tools/check_sites.sh snapshot HOST...   save the source pages BEFORE enabling a site
#   tools/check_sites.sh check HOST...      after enabling: compare and test the translated version
# IGNORE (env, regex) drops lines that legitimately change on every request (nonce, csrf, timestamps).
set -euo pipefail
mode=${1:?snapshot|check}; shift
dir="$(dirname "$0")/../data/snapshots"; mkdir -p "$dir"
ignore=${IGNORE:-'nonce=|csrf|__cf|data-ts='}
fail() { echo "FAIL $1: $2"; exit 1; }
fetch() { curl -sS --max-time 30 "$@"; }

for host in "$@"; do
  if [[ $mode == snapshot ]]; then
    fetch "https://$host/" | grep -Ev "$ignore" > "$dir/$host.html" || true
    echo "saved $dir/$host.html"; continue
  fi
  [[ -f $dir/$host.html ]] || fail "$host" "no snapshot, run snapshot first"
  fetch "https://$host/" | grep -Ev "$ignore" | cmp -s - "$dir/$host.html" \
    || fail "$host" "source page changed (diff <(curl -s https://$host/) $dir/$host.html)"
  for lang in en zh ru; do
    page=$(fetch -L -w '\n%{http_code}' "https://$host/$lang/")
    code=${page##*$'\n'}; page=${page%$'\n'*}
    [[ $code == 200 ]] || fail "$host" "/$lang/ returned $code"
    grep -q "<html[^>]*lang=\"$lang\"" <<<"$page" || fail "$host" "/$lang/ has no lang=\"$lang\""
    grep -q "hreflang=\"$lang\"" <<<"$page" || fail "$host" "/$lang/ has no hreflang"
  done
  # every local stylesheet and script still loads from the translated page
  while read -r asset; do
    code=$(fetch -o /dev/null -w '%{http_code}' "https://$host$asset")
    [[ $code == 200 ]] || fail "$host" "asset $asset returned $code"
  done < <(grep -oE '(href|src)="/[^/"][^"]*\.(css|js)(\?[^"]*)?"' <<<"$page" | cut -d'"' -f2 | sort -u)
  loc=$(fetch -o /dev/null -w '%{redirect_url}' -H 'Accept-Language: zh-CN,zh;q=0.9' "https://$host/")
  [[ $loc == "https://$host/zh/" ]] || fail "$host" "Chinese browser not redirected (got '$loc')"
  # a bot (no Accept-Language) must stay on the source site; the app may still redirect on its own
  read -r code loc < <(fetch -o /dev/null -w '%{http_code} %{redirect_url}\n' -A Googlebot "https://$host/")
  [[ $code -lt 400 ]] || fail "$host" "bot without Accept-Language got $code"
  [[ ! ${loc:-} =~ ^https://$host/(en|zh|ru)/ ]] || fail "$host" "bot redirected to $loc"
  fetch -o /dev/null -w '%{http_code}' "https://$host/_polyglot/status" | grep -q 200 || fail "$host" "status endpoint"
  echo "OK $host"
done
