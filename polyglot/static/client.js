/* polyglot: translate text that page scripts add after load. Served on translated pages only. */
(function () {
  var lang = document.documentElement.lang;
  if (!lang || !window.MutationObserver || !window.fetch) return;
  var SKIP = "script,style,code,pre,kbd,samp,textarea,svg,math,noscript,[translate=no],.notranslate";
  var WORD = /[^\W\d_]{2}/u;
  var done = new WeakMap(); // node -> text we wrote, so our own writes are ignored
  var pending = new Map();  // trimmed text -> [nodes]
  var timer = null;

  function want(node) {
    var t = node.nodeValue;
    if (!t || !WORD.test(t) || done.get(node) === t) return false;
    var el = node.parentElement;
    return el && !el.closest(SKIP);
  }
  function add(node) {
    if (!want(node)) return;
    var key = node.nodeValue.trim();
    if (key.length > 500) return;
    (pending.get(key) || pending.set(key, []).get(key)).push(node);
    if (!timer) timer = setTimeout(flush, 300);
  }
  function walk(root) {
    if (root.nodeType === 3) return add(root);
    if (root.nodeType !== 1 || root.closest(SKIP)) return;
    var it = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), n;
    while ((n = it.nextNode())) add(n);
  }
  // the page without its language, plus the hash when it is not an anchor of the page (/#marie)
  function path() {
    var id = location.hash.slice(1), p = location.pathname.replace(/^\/[a-z]{2}(?=\/|$)/, "") || "/";
    return id && !document.getElementById(id) ? p + "#" + id : p;
  }
  function links(root) {
    if (root.nodeType !== 1) return;
    var prefix = "/" + lang;
    [root].concat(Array.from(root.querySelectorAll("a[href^='/']"))).forEach(function (a) {
      var h = a.tagName === "A" && a.getAttribute("href");
      if (!h || h.charAt(0) !== "/" || h.charAt(1) === "/" || /^\/(en|zh|ru|fr)(\/|$)/.test(h)) return;
      if (h.split(/[?#]/)[0].split("/").pop().indexOf(".") >= 0) return;
      a.setAttribute("href", prefix + h);
    });
  }
  function flush() {
    timer = null;
    var texts = Array.from(pending.keys()).slice(0, 200), batch = new Map();
    texts.forEach(function (k) { batch.set(k, pending.get(k)); pending.delete(k); });
    if (pending.size) timer = setTimeout(flush, 300);
    fetch("/_polyglot/lookup", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({lang: lang, texts: texts, path: path()}), credentials: "same-origin"})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data) return;
        data.translations.forEach(function (tr, i) {
          if (tr == null) return;
          batch.get(texts[i]).forEach(function (node) {
            var v = node.nodeValue, lead = v.match(/^\s*/)[0], trail = v.match(/\s*$/)[0];
            if (v.trim() !== texts[i]) return; // changed again meanwhile
            node.nodeValue = lead + tr + trail;
            done.set(node, node.nodeValue);
          });
        });
      }).catch(function () {});
  }
  new MutationObserver(function (records) {
    records.forEach(function (r) {
      if (r.type === "characterData") add(r.target);
      else r.addedNodes.forEach(function (n) { walk(n); links(n); });
    });
  }).observe(document.body, {childList: true, subtree: true, characterData: true});
})();
