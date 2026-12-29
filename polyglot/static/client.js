/* polyglot: translate text that page scripts add after load. Served on translated pages only. */
(function () {
  var lang = document.documentElement.lang;
  if (!lang || !window.MutationObserver || !window.fetch) return;
  var known = [lang].concat(Array.from(document.querySelectorAll("link[hreflang]")).map(function (l) { return l.hreflang; }));
  var SKIP = "script,style,code,pre,kbd,samp,textarea,svg,math,noscript,.katex,[translate=no],.notranslate";
  var WORD = /[^\W\d_]{2}/u;
  var done = new WeakMap(); // node -> text we wrote, so our own writes are ignored
  var pending = new Map();  // trimmed text -> [nodes]
  var timer = null;

  function squash(s) { return s.replace(/\s+/g, " ").trim(); }
  // "$x^2$" for an element KaTeX rendered from it, else ""
  function tex(el) {
    if (el.nodeType !== 1) return "";
    var k = ".katex,.katex-display";
    if (!el.matches(k) && !(el.firstElementChild && el.firstElementChild.matches(k))) return "";
    var a = el.querySelector("annotation"), d = el.querySelector(".katex-display") || el.matches(".katex-display") ? "$$" : "$";
    return a ? d + squash(a.textContent) + d : "";
  }
  // KaTeX cuts a sentence around each formula: the text nodes and formulas it is made of, or null if node is whole
  function sentence(node) {
    var first = node, last = node, n;
    while ((n = first.previousSibling) && (n.nodeType === 3 || tex(n))) first = n;
    while ((n = last.nextSibling) && (n.nodeType === 3 || tex(n))) last = n;
    var run = [];
    for (n = first; ; n = n.nextSibling) { run.push(n); if (n === last) break; }
    return run.some(tex) ? run : null;
  }
  function source(run) { return run.map(function (n) { return tex(n) || n.nodeValue; }).join(""); }
  function rebuild(run, src, tr) {
    if (run.some(function (n) { return n.parentNode !== run[0].parentNode || !n.parentNode; }) || source(run) !== src) return;
    var formulas = run.filter(tex), out = [], rest = tr;
    while (formulas.length) {
      var best = -1, at = Infinity;
      formulas.forEach(function (f, i) {
        var p = rest.indexOf(tex(f));
        if (p >= 0 && (p < at || (p === at && tex(f).length > tex(formulas[best]).length))) { best = i; at = p; }
      });
      if (best < 0) return;
      out.push(rest.slice(0, at), formulas[best]);
      rest = rest.slice(at + tex(formulas[best]).length);
      formulas.splice(best, 1);
    }
    out.push(rest);
    out[0] = src.match(/^\s*/)[0] + out[0];
    out[out.length - 1] += src.match(/\s*$/)[0];
    var parent = run[0].parentNode, end = run[run.length - 1].nextSibling;
    run.forEach(function (n) { if (n.nodeType === 3) n.remove(); });
    out.forEach(function (x) {
      if (typeof x === "string") { if (!x) return; x = document.createTextNode(x); done.set(x, x.nodeValue); }
      parent.insertBefore(x, end);
    });
  }
  function want(node) {
    var t = node.nodeValue;
    if (!t || !WORD.test(t) || done.get(node) === t) return false;
    var el = node.parentElement;
    return el && !el.closest(SKIP);
  }
  function add(node) {
    if (!want(node)) return;
    var run = sentence(node), src = run && source(run);
    var key = run ? squash(src) : node.nodeValue.trim();
    if (key.length > (run ? 2000 : 500)) return;
    var waiting = pending.get(key) || pending.set(key, []).get(key);
    if (run) {
      if (!waiting.some(function (w) { return w.run && w.run[0] === run[0]; })) waiting.push({run: run, src: src});
    } else waiting.push(node);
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
      if (!h || h.charAt(0) !== "/" || h.charAt(1) === "/" || known.indexOf(h.split(/[\/?#]/)[1]) >= 0) return;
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
            if (node.run) return rebuild(node.run, node.src, tr);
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
