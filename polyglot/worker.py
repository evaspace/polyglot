"""Background worker: drains the queue in batches, fails over between engines, backs off on rate limits."""
import asyncio
import logging
import re
import time
from typing import Callable

from .keys import _PH, placeholders_ok, protect, unprotect

_ORDINAL = re.compile(r"(\{\d+\})(?:e|er|re)\b")  # "{0}e" alone is read as a typo by the engines, "{0}ème" is not

_LET = re.compile(r"\bSoi(?:en)?t (?=\{\d+\}(?:[.,;:]| ?$))")  # "Soit {0}." is read as "either", not "let"
_EXERCISE = re.compile(r"\bex\. ?(?=\{\d+\})")  # "ex. {0}" is read as "e.g.", not "exercise"

log = logging.getLogger("polyglot.worker")


def _french(key: str) -> str:
    """Reword what the engines misread."""
    return _EXERCISE.sub("exercice ", _LET.sub("On considère ", _ORDINAL.sub(r"\1ème", key)))


class Worker:
    budget = 3000      # characters per engine request
    parallel = 4       # visitors translated at once while they wait
    max_backoff = 3600

    def __init__(self, store, engines, langs, source_of: Callable[[str], str], sleep=asyncio.sleep):
        self.store, self.engines, self.langs = store, engines, langs
        self.source_of, self.sleep = source_of, sleep
        self.fails = {e: 0 for e in engines}
        self.until = {e: 0.0 for e in engines}
        self.waiting = 0
        self.dropped = 0
        self.translated = 0

    def _engine(self):
        now = time.time()
        return next((e for e in self.engines if self.until[e] <= now), None)

    def _delay(self, engine) -> int:
        return min(self.max_backoff, 60 * 2 ** (self.fails[engine] - 1))

    def _batches(self, rows):
        batch, size = [], 0
        for key in rows:
            if batch and size + len(key) > self.budget:
                yield batch
                batch, size = [], 0
            batch.append(key)
            size += len(key)
        if batch:
            yield batch

    async def step(self) -> int:
        """Translate one round of pending strings; return how many were saved."""
        done = 0
        for lang in self.langs:
            groups: dict[str, list[str]] = {}
            for key, site in self.store.pending_rows(lang, 200):
                groups.setdefault(self.source_of(site), []).append(key)
            for source, keys in groups.items():
                if source == lang:
                    self.store.drop(lang, keys)
                    continue
                for batch in self._batches(keys):
                    while True:
                        engine = self._engine()
                        if engine is None:
                            return done
                        saved = await self._translate(engine, lang, source, batch)
                        if saved is None:
                            if self._engine() is None:
                                await self.sleep(self._delay(engine))
                                self.until[engine] = 0.0
                                return done
                            continue
                        done += saved
                        break
        return done

    async def _translate(self, engine, lang: str, source: str, batch: list[str]) -> int | None:
        """Translate and save one batch; None if the engine failed (it is then backed off)."""
        names = self.store.names()
        sent = [protect(_french(k) if source == "fr" else k, names) for k in batch]
        try:
            result = await engine.translate([t for t, _ in sent], lang, source)
        except Exception as exc:  # rate limit or network: back off this engine
            self.fails[engine] += 1
            delay = self._delay(engine)
            log.warning("%s failed (%r), backing off %ss", engine.name, exc, delay)
            self.until[engine] = time.time() + delay
            return None
        self.fails[engine] = 0
        result = [unprotect(v, len(_PH.findall(k)), used, lang not in ("zh", "ja")) if v else None
                  for k, (_, used), v in zip(batch, sent, result)]
        good = {k: v.strip() for k, v in zip(batch, result) if v and placeholders_ok(k, v)}
        bad = [k for k in batch if k not in good]
        if engine is self.engines[0]:  # a fallback returning nothing is no proof the string cannot be translated
            self.dropped += len(bad)
            self.store.drop(lang, bad)
        self.store.save(lang, good)
        self.translated += len(good)
        return len(good)

    async def now(self, lang: str, source: str, keys: list[str], timeout: float = 3.0) -> None:
        """Translate queued keys while a visitor waits, at most timeout seconds, first engine only (the batched one).
        Whatever is not done in time stays in the queue."""
        engine = self.engines[0]
        keys = [k for k in keys if self.store.is_queued(lang, k)]
        if not keys or source == lang or self.until[engine] > time.time() or self.waiting >= self.parallel:
            return
        self.waiting += 1
        try:
            await asyncio.wait_for(self._all(engine, lang, source, keys), timeout)
        except asyncio.TimeoutError:
            pass
        except Exception:  # never break a page
            log.exception("on-demand translation failed")
        finally:
            self.waiting -= 1

    async def _all(self, engine, lang, source, keys):
        await asyncio.gather(*(self._translate(engine, lang, source, b) for b in self._batches(keys)))

    async def run(self, interval: float = 3.0) -> None:
        while True:
            try:
                n = await self.step()
            except Exception:  # never let the worker die
                log.exception("worker step failed")
                n = 0
            await self.sleep(interval if n else 30)

    def status(self) -> dict:
        now = time.time()
        return {"translated": self.translated, "dropped": self.dropped,
                "engines": {e.name: {"fails": self.fails[e], "backoff_s": max(0, round(self.until[e] - now))}
                            for e in self.engines}}
