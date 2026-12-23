import pytest

from polyglot.engine import RateLimited
from polyglot.store import Store
from polyglot.worker import Worker


class FakeEngine:
    name = "fake"

    def __init__(self, fail=0, result=None):
        self.fail, self.calls, self.result = fail, [], result

    async def translate(self, texts, lang, source):
        self.calls.append((tuple(texts), lang, source))
        if self.fail:
            self.fail -= 1
            raise RateLimited()
        return [self.result or f"[{lang}]{t}" for t in texts]


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "db"), str(tmp_path / "o"), str(tmp_path / "g"))


def make(store, engines, sleeps):
    async def sleep(s):
        sleeps.append(s)
    return Worker(store, engines, ["en", "zh"], source_of=lambda site: "fr", sleep=sleep)


async def test_worker_drains_queue(store):
    store.enqueue("en", ["Bonjour", "Merci"], "s")
    store.enqueue("zh", ["Bonjour"], "s")
    w = make(store, [FakeEngine()], [])
    assert await w.step() == 3
    assert store.lookup("en", "Merci") == "[en]Merci" and store.lookup("zh", "Bonjour") == "[zh]Bonjour"
    assert store.pending("en", 9) == []


async def test_backoff_on_rate_limit(store):
    store.enqueue("en", ["Bonjour"], "s")
    eng, sleeps = FakeEngine(fail=2), []
    w = make(store, [eng], sleeps)
    assert await w.step() == 0
    assert await w.step() == 0
    assert await w.step() == 1
    assert sleeps == [60, 120]


async def test_failover_to_second_engine(store):
    store.enqueue("en", ["Bonjour"], "s")
    first, second, sleeps = FakeEngine(fail=1), FakeEngine(), []
    w = make(store, [first, second], sleeps)
    assert await w.step() == 1 and sleeps == [] and len(second.calls) == 1


async def test_placeholder_mismatch_dropped(store):
    store.enqueue("en", ["Né {0} fois"], "s")
    w = make(store, [FakeEngine(result="Born times")], [])
    await w.step()
    assert store.lookup("en", "Né {0} fois") is None and store.pending("en", 9) == []
    assert w.dropped == 1


async def test_batches_respect_char_budget(store):
    store.enqueue("en", ["a" * 400 + f" mot{i}" for i in range(20)], "s")
    eng = FakeEngine()
    w = make(store, [eng], [])
    w.budget = 1000
    await w.step()
    assert all(sum(len(t) for t in c[0]) <= 1000 for c in eng.calls) and len(eng.calls) > 1


async def test_proper_nouns_kept_verbatim(tmp_path):
    (tmp_path / "g").write_text("@Opticars\nBonjour\n", encoding="utf-8")
    store = Store(str(tmp_path / "db"), str(tmp_path / "o"), str(tmp_path / "g"))
    assert store.lookup("en", "Opticars") == "Opticars"
    store.enqueue("en", ["Opticars compare {0} voitures"], "s")
    eng = FakeEngine()
    await make(store, [eng], []).step()
    assert eng.calls[0][0] == ("{1} compare {0} voitures",)
    assert store.lookup("en", "Opticars compare {0} voitures") == "[en]Opticars compare {0} voitures"


def test_pending_by_site(store):
    store.enqueue("en", ["Bonjour", "Merci"], "a.pierref.eu")
    store.enqueue("zh", ["Bonjour"], "b.pierref.eu")
    assert store.pending_by_site() == {"a.pierref.eu": {"en": 2}, "b.pierref.eu": {"zh": 1}}


async def test_now_translates_while_the_visitor_waits(store):
    store.enqueue("en", ["Bonjour"], "s")
    w = make(store, [FakeEngine()], [])
    await w.now("en", "fr", ["Bonjour", "jamais mis en file"])
    assert store.lookup("en", "Bonjour") == "[en]Bonjour"
    assert store.lookup("en", "jamais mis en file") is None


async def test_now_gives_up_and_keeps_the_queue(store):
    import asyncio

    class Slow(FakeEngine):
        async def translate(self, *a):
            await asyncio.sleep(5)
    store.enqueue("en", ["Bonjour"], "s")
    w = make(store, [Slow()], [])
    await w.now("en", "fr", ["Bonjour"], timeout=0.05)
    assert store.pending("en", 9) == ["Bonjour"] and w.waiting == 0


async def test_soit_before_a_formula_is_sent_as_on_considere(store):
    store.enqueue("en", ["Soit {0}. Justifier.", "Soit {0} % de plus", "TD, ex. {0}"], "s")
    engine = FakeEngine()
    await make(store, [engine], ["en"]).step()
    assert set(engine.calls[0][0]) == {"On considère {0}. Justifier.", "Soit {0} % de plus", "TD, exercice {0}"}
    assert store.lookup("en", "Soit {0}. Justifier.") is not None


async def test_empty_answer_of_a_fallback_keeps_the_string_queued(store):
    class Empty(FakeEngine):
        async def translate(self, texts, lang, source):
            return [""] * len(texts)
    store.enqueue("en", ["Bonjour"], "s")
    w = make(store, [FakeEngine(fail=9), Empty()], ["en"])
    await w.step()
    assert store.pending("en", 9) == ["Bonjour"] and w.dropped == 0
