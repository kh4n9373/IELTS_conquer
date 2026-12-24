"""Writes the explanations of one test. The AI is called without a connection."""

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta

from ...shared.domain.clock import Clock
from ...shared.domain.jobs import after_failure
from ..domain.explanations import (
    REPLY_SCHEMA,
    Explanation,
    Item,
    batches,
    build_prompt,
    key_changed,
    outdated,
    parse_reply,
)
from .ports import BeginJob, Claim, ClaimedJob, Code, GiveBack, Llm, LlmError

log = logging.getLogger("npa.explain")

LEASE = timedelta(minutes=10)
PARALLEL = 3


def _queue_changed(work: ClaimedJob, loaded: list[Item]) -> None:
    """Queues the next job when a key changed after this one read it."""
    items = work.questions()
    if key_changed(outdated(items, work.stored(items)), loaded):
        work.queue_next()


@dataclass(frozen=True)
class WriteExplanations:
    begin: BeginJob
    give_back: GiveBack
    llm: Llm
    now: Clock

    def __call__(self, job: Claim) -> None:
        with self.begin(job) as work:
            loaded = work.questions()
            todo = outdated(loaded, work.stored(loaded))
        groups = batches(todo)
        with ThreadPoolExecutor(max_workers=PARALLEL) as threads:
            results = list(threads.map(self._explain, groups))
        found = [e for r in results if not isinstance(r, LlmError) for e in r]
        errors = [r for r in results if isinstance(r, LlmError)]
        if groups and len(errors) == len(groups):
            self._fail(job, loaded, errors[-1].code)
        else:
            self._finish(job, loaded, found)

    def _explain(self, batch: list[Item]) -> list[Explanation] | LlmError:
        try:
            return parse_reply(batch, self.llm(build_prompt(batch), REPLY_SCHEMA))
        except LlmError as err:
            return err
        except Exception:  # Exception text can hold reply content, so it is dropped.
            return LlmError("provider_error")

    def _finish(self, job: Claim, loaded: list[Item], found: list[Explanation]) -> None:
        now = self.now()
        items = {i.question_id: i for i in loaded}
        with self.begin(job) as work:
            work.hold_key()
            if not work.finish(now):
                return  # lost the lease: another claim writes the result
            work.save([(items[e.question_id], e) for e in found])
            _queue_changed(work, loaded)

    def _fail(self, job: Claim, loaded: list[Item], code: Code) -> None:
        now = self.now()
        state, retry_at = after_failure(job.attempts, code, now)
        self.give_back(job, state, code, retry_at, now)
        log.warning("explain job %s: %s", job.id, code)
        with self.begin(job) as work:
            work.hold_key()
            _queue_changed(work, loaded)  # no-op unless that was the last try
