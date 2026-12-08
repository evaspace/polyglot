import json

import pytest

from polyglot.store import Store


@pytest.fixture
def store(tmp_path):
    (tmp_path / "overrides").mkdir()
    (tmp_path / "overrides" / "en.json").write_text(json.dumps({"Projets": "Work"}))
    (tmp_path / "glossary.txt").write_text("Opticars\n# comment\nGroq\n")
    return Store(str(tmp_path / "db.sqlite"), str(tmp_path / "overrides"), str(tmp_path / "glossary.txt"))


def test_override_beats_mt(store):
    store.save("en", {"Projets": "Projects"})
    assert store.lookup("en", "Projets") == "Work"


def test_glossary_term_returned_as_is(store):
    assert store.lookup("zh", "Opticars") == "Opticars"
    store.enqueue("zh", ["Groq"], "x")
    assert store.pending("zh", 10) == []


def test_enqueue_skips_known_email_phone_and_long(store):
    store.save("en", {"Bonjour": "Hello"})
    store.enqueue("en", ["Bonjour", "Écrire à a.b@c.fr", "Tel +33 6 12 34 56 78", "x" * 501, "Merci"], "s")
    assert store.pending("en", 10) == ["Merci"]


def test_enqueue_counts_hits_once_per_key(store):
    store.enqueue("en", ["Merci"], "s")
    store.enqueue("en", ["Merci"], "s")
    assert store.pending("en", 10) == ["Merci"]


def test_save_dequeues(store):
    store.enqueue("en", ["Merci"], "s")
    store.save("en", {"Merci": "Thanks"})
    assert store.pending("en", 10) == [] and store.lookup("en", "Merci") == "Thanks"


def test_human_not_overwritten_by_mt(store):
    store.save("en", {"Merci": "Thank you"}, origin="human")
    store.save("en", {"Merci": "Thanks"})
    assert store.lookup("en", "Merci") == "Thank you"


def test_unknown_is_none(store):
    assert store.lookup("ru", "Inconnu") is None


def test_stats(store):
    store.save("en", {"A b": "A b"})
    store.enqueue("en", ["Cd ef"], "s")
    assert store.stats()["en"] == {"translated": 1, "queued": 1}


def test_seed_from_json(store, tmp_path):
    p = tmp_path / "en.json"
    p.write_text(json.dumps({"Projets": "Projects", "Contact rapide": "Quick contact"}))
    assert store.import_json("en", str(p), origin="human") == 2
    assert store.lookup("en", "Contact rapide") == "Quick contact"


def test_override_key_may_hold_placeholders(tmp_path):
    (tmp_path / "o").mkdir()
    (tmp_path / "o" / "en.json").write_text('{"{0} dans le monde": "{0} worldwide"}', encoding="utf-8")
    s = Store(str(tmp_path / "db"), str(tmp_path / "o"), str(tmp_path / "g"))
    assert s.lookup("en", "{0} dans le monde") == "{0} worldwide"
