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
from .ports import BeginJob, Claim, ClaimedJob, Code, GiveBack, Llm, LlmCut, LlmError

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
    again: Llm  # asked for the questions that the first reply lacks
    now: Clock

    def __call__(self, job: Claim) -> None:
        with self.begin(job) as work:
            loaded = work.questions()
            todo = outdated(loaded, work.stored(loaded))
        groups = batches(todo)
        with ThreadPoolExecutor(max_workers=PARALLEL) as threads:
            results = list(threads.map(self._explain, groups))
        found = [e for written, _ in results for e in written]
        codes = [code for _, code in results if code]
        if codes and not found:
            self._fail(job, loaded, codes[-1])
        else:
            self._finish(job, loaded, found, codes[-1] if codes else None, len(todo) - len(found))

    def _explain(self, batch: list[Item]) -> tuple[list[Explanation], Code | None]:
        """What was written, and why some is missing. A question is asked for twice at most."""
        found: list[Explanation] = []
        left = batch
        for llm in (self.llm, self.again):
            try:
                try:
                    reply, cut = llm(build_prompt(left), REPLY_SCHEMA), False
                except LlmCut as err:
                    reply, cut = err.reply, True
                found += parse_reply(left, reply, cut=cut)
            except LlmError as err:
                return found, err.code
            except Exception:  # Exception text can hold reply content, so it is dropped.
                return found, "provider_error"
            written = {e.question_id for e in found}
            left = [i for i in batch if i.question_id not in written]
            if not left:
                return found, None
        return found, "bad_reply"

    def _finish(
        self, job: Claim, loaded: list[Item], found: list[Explanation], code: Code | None, missing: int
    ) -> None:
        """Saves what was written. With a `code` some is missing: the next try asks only for that."""
        now = self.now()
        items = {i.question_id: i for i in loaded}
        state, retry_at = after_failure(job.attempts, code, now) if code else ("done", None)
        with self.begin(job) as work:
            work.hold_key()
            if not work.finish(state, code, retry_at, now):
                return  # lost the lease: another claim writes the result
            work.save([(items[e.question_id], e) for e in found])
            _queue_changed(work, loaded)
        if code:
            log.warning(
                "explain job %s: %s, %s questions still without an explanation", job.id, code, missing
            )

    def _fail(self, job: Claim, loaded: list[Item], code: Code) -> None:
        now = self.now()
        state, retry_at = after_failure(job.attempts, code, now)
        self.give_back(job, state, code, retry_at, now)
        log.warning("explain job %s: %s", job.id, code)
        with self.begin(job) as work:
            work.hold_key()
            _queue_changed(work, loaded)  # no-op unless that was the last try
