import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_french", Path(__file__).parent.parent / "tools" / "check_french.py")
cf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cf)


def test_looks_french():
    assert cf.looks_french("Comparer deux voitures avec le simulateur", set())
    assert not cf.looks_french("Compare two cars with the simulator", set())
    assert not cf.looks_french("Сравнить две машины", set())
    assert not cf.looks_french("Morgan Pierrefeu", set())
    assert not cf.looks_french("Le Mans et la course", {"Le Mans et la course"})


def test_visible_texts_skips_scripts():
    page = "<head><title>x</title></head><body><p>Bonjour le monde</p><script>var a = 'le la les';</script></body>"
    assert list(cf.visible_texts(page)) == ["Bonjour le monde"]
