from pathlib import Path

import pytest

from polyglot.html import strings, translate

FIX = Path(__file__).parent / "fixtures"


def table(d):
    return d.get


def test_skips_code_script_notranslate():
    page = ('<p>Bonjour</p><code>Bonjour</code><script>x="Bonjour"</script>'
            '<span translate="no">Bonjour</span><div class="a notranslate"><b>Bonjour</b></div>')
    assert strings(page) == ["Bonjour"]
    out, _ = translate(page, table({"Bonjour": "Hello"}), "en", "/en")
    assert out.count("Hello") == 1 and out.count("Bonjour") == 4


def test_inline_markup_kept_intact():
    out, _ = translate('<p>Cliquez <a href="/x">ici</a> pour voir</p>',
                       table({"Cliquez": "Click", "ici": "here", "pour voir": "to see"}), "en", "/en")
    assert out == '<p>Click <a href="/en/x">here</a> to see</p>'


def test_links_prefixed_but_not_assets_or_external():
    page = ('<a href="/a">a</a><a href="//cdn/x">b</a><link href="/s.css"><a href="/">h</a>'
            '<form action="/login"><button formaction="/b/c?x=1">')
    out, _ = translate(page, lambda k: None, "en", "/en")
    assert 'href="/en/a"' in out and 'href="//cdn/x"' in out and 'href="/s.css"' in out
    assert 'href="/en/"' in out and 'action="/en/login"' in out and 'formaction="/en/b/c?x=1"' in out


def test_missing_reported_and_source_kept():
    out, missing = translate("<p>Inconnu</p><p>Inconnu</p>", lambda k: None, "en", "/en")
    assert out.count("Inconnu") == 2 and missing == ["Inconnu"]


def test_numbers_reinserted():
    out, _ = translate("<p>Né 1 234 fois en 1990</p>", table({"Né {0} fois en {1}": "Born {0} times in {1}"}), "en", None)
    assert out == "<p>Born 1 234 times in 1990</p>"


def test_bad_placeholder_translation_ignored():
    out, _ = translate("<p>Né 5 fois en 1990</p>", table({"Né {0} fois en {1}": "Born"}), "en", None)
    assert out == "<p>Né 5 fois en 1990</p>"


def test_submit_value_translated_text_input_not():
    page = '<input type="submit" value="Envoyer"><input type="text" value="Envoyer">'
    out, _ = translate(page, table({"Envoyer": "Send"}), "en", "/en")
    assert out == '<input type="submit" value="Send"><input type="text" value="Envoyer">'


def test_attributes_title_and_meta():
    page = ('<head><title>Accueil</title><meta name="description" content="Mon site"></head>'
            '<img alt="Une fusée" src="/a.png"><textarea placeholder="Votre avis">Texte</textarea>')
    out, _ = translate(page, table({"Accueil": "Home", "Mon site": "My site", "Une fusée": "A rocket",
                                    "Votre avis": "Your review", "Texte": "Text"}), "en", None)
    assert "<title>Home</title>" in out and 'content="My site"' in out and 'alt="A rocket"' in out
    assert 'placeholder="Your review"' in out and ">Texte</textarea>" in out


def test_html_lang_set():
    out, _ = translate('<html lang="fr" class="x"><body></body></html>', lambda k: None, "zh", "/zh")
    assert out.startswith('<html lang="zh" class="x">')


def test_translation_is_escaped():
    out, _ = translate("<p>Bonjour</p>", table({"Bonjour": "<b>&</b>"}), "en", None)
    assert out == "<p>&lt;b&gt;&amp;&lt;/b&gt;</p>"


@pytest.mark.parametrize("name", ["opticars", "fusee", "tonprenom", "blog", "epita"])
def test_untouched_page_is_identical(name):
    page = (FIX / f"{name}.html").read_text(encoding="utf-8")
    assert translate(page, lambda k: None, "fr", None)[0] == page
    assert strings(page)  # real pages have text


def test_long_paragraph_translated_sentence_by_sentence():
    from polyglot.html import translate
    first = "Première phrase assez longue pour remplir le paragraphe " + "x" * 300 + "."
    second = "Deuxième phrase, elle aussi bien remplie " + "y" * 200 + " !"
    page = f"<p>{first} {second}</p>"
    table = {first: "First.", second: "Second!"}
    out, missing = translate(page, table.get, "en", None)
    assert out == "<p>First. Second!</p>" and missing == []
    out, missing = translate(page, {first: "First."}.get, "en", None)
    assert out == page and missing == [second]


def test_page_name_kept_and_sentence_shared():
    out, missing = translate("<h1>Chloé dans le monde</h1>", table({"{0} dans le monde": "{0} in the world"}),
                             "en", "/en", "chloe")
    assert out == "<h1>Chloé in the world</h1>" and missing == []


def test_notranslate_links_stay_in_the_language():
    out, _ = translate('<p translate="no"><a href="/prenom/marie/">Marie</a></p>', lambda k: None, "en", "/en")
    assert 'href="/en/prenom/marie/"' in out


def test_relative_links_follow_base():
    page = '<base href="/"><a href="./">Accueil</a><a class="x" href="#bas">Bas</a><link href="style.css">'
    out, _ = translate(page, lambda k: None, "en", "/en")
    assert 'href="/en/"' in out and 'href="/en/#bas"' in out and 'href="style.css"' in out
    assert '<a href="#bas">' in translate('<a href="#bas">Bas</a>', lambda k: None, "en", "/en")[0]


def test_name_links_protected():
    from polyglot.html import protect_links
    from polyglot.sites import Site
    site = Site("h", names=r"^/prenom/([^/]+)/$")
    out = protect_links('<a href="/prenom/marie/">Marie</a><a href="/prenom/marie/">Sa fiche</a>', site.name_of)
    assert out == '<a href="/prenom/marie/" translate="no">Marie</a><a href="/prenom/marie/">Sa fiche</a>'


def test_text_next_to_a_notranslate_element():
    t = table({"Proches :": "Close:", "et d'autres": "and others"})
    out, missing = translate('<p>Proches : <a translate="no">Vide</a> et d\'autres</p>', t, "en", None)
    assert out == '<p>Close: <a translate="no">Vide</a> and others</p>' and missing == []


def test_lone_ordinals():
    page = "<td>1er</td><td>2e</td><td>13e</td><td>22e</td>"
    assert translate(page, lambda k: None, "en", None)[0] == "<td>1st</td><td>2nd</td><td>13th</td><td>22nd</td>"
    assert translate("<td>8e</td>", lambda k: None, "zh", None)[0] == "<td>第8</td>"
    assert translate("<td>8e</td>", lambda k: None, "ru", None)[0] == "<td>8-е</td>"


def test_raw_lower_than_in_a_formula_does_not_cut_the_sentence():
    page, missing = translate("<p>Si $a < b$ alors <b>oui</b></p>", {"Si {0} alors": "If {0} then"}.get, "en", None)
    assert page == "<p>If $a &lt; b$ then <b>oui</b></p>" and missing == ["oui"]


def test_long_text_is_never_split_inside_a_formula():
    raw = "Soit $E = a ; b$ donné. " + "Une phrase assez longue pour depasser. " * 13
    _, missing = translate(f"<p>{raw}</p>", lambda k: None, "en", None)
    assert missing == ["Soit {0} donné.", "Une phrase assez longue pour depasser."]
