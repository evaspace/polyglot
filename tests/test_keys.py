from polyglot.keys import denormalise, normalise


def test_numbers_share_one_key():
    a, na = normalise("Né 1 234 fois en 1990")
    b, nb = normalise("Né 56 fois  en\n2001")
    assert a == b == "Né {0} fois en {1}"
    assert na == ["1 234", "1990"] and nb == ["56", "2001"]


def test_entities_unescaped_and_whitespace_collapsed():
    assert normalise("  L&#39;été&nbsp;arrive ")[0] == "L'été arrive"


def test_denormalise_puts_numbers_back():
    assert denormalise("Born {0} times in {1}", ["1 234", "1990"]) == "Born 1 234 times in 1990"


def test_denormalise_rejects_lost_or_extra_placeholder():
    assert denormalise("Born {0} times", ["5", "1990"]) is None
    assert denormalise("Born {0} {0} {1}", ["5", "1990"]) is None


def test_no_numbers():
    assert normalise("Bonjour") == ("Bonjour", [])


def test_protect_names_roundtrip():
    from polyglot.keys import protect, unprotect
    text, used = protect("Opticars compare {0} voitures, pas opticarsx", ["Opticars"])
    assert text == "{1} compare {0} voitures, pas opticarsx" and used == ["Opticars"]
    assert unprotect("{1} compares {0} cars", 1, used) == "Opticars compares {0} cars"
    assert unprotect("compares {0} cars", 1, used) is None


def test_unprotect_restores_spaces_around_names():
    from polyglot.keys import unprotect
    assert unprotect("{1} | {0}D{2}Architecture", 1, ["Larchitect", "Discord"]) == "Larchitect | {0}D Discord Architecture"
    assert unprotect("{1}架构", 1, ["Discord"], spaced=False) == "Discord架构"


def test_page_name_becomes_a_placeholder():
    from polyglot.keys import is_name
    assert normalise("Les 12 Chloé sont nés après 1990", "chloe") == \
        ("Les {0} {1} sont nés après {2}", ["12", "Chloé", "1990"])
    assert normalise("Jean-Pierre dans le monde", "jean-pierre") == ("{0} dans le monde", ["Jean-Pierre"])
    assert normalise("Marielle et Anne-Marie, MARIE", "marie")[1] == ["Marie", "MARIE"]  # part of a compound: kept too
    assert normalise("une rose rouge", "rose") == ("une rose rouge", [])       # a word, not the name
    assert normalise("Le plus donné", "le") == ("Le plus donné", [])           # common French word
    assert is_name("Chloé", "chloe") and not is_name("Chloé et Léa", "chloe")


def test_latex_is_one_placeholder():
    key, values = normalise(r"Soit $x\in\mathbb R$. $x>3 \Rightarrow x^{2}>9$ ? Justifier en 2 lignes.")
    assert key == "Soit {0}. {1} ? Justifier en {2} lignes."
    assert values == [r"$x\in\mathbb R$", r"$x>3 \Rightarrow x^{2}>9$", "2"]
    assert normalise(r"$$\frac{1}{2}$$ et \(a_1\)")[0] == "{0} et {1}"


def test_prices_are_not_latex():
    assert normalise("5$/mois ou 10$ par an")[0] == "{0}$/mois ou {1}$ par an"
    assert normalise("entre $5 et $10")[0] == "entre ${0} et ${1}"


def test_english_ordinals_follow_the_number():
    assert [denormalise("{0}th year", [n]) for n in ("1", "2", "3", "4", "12", "22")] == \
        ["1st year", "2nd year", "3rd year", "4th year", "12th year", "22nd year"]
