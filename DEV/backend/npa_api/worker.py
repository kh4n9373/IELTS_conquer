"""`npa-worker`: reads uploaded files (OCR), and writes explanations when `AI_EXPLANATIONS=1`.

Jobs are claimed through definer functions. Everything else runs under the owning teacher's identity.
"""

import logging
import os
import signal
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType

import httpx

from .authoring.application.ocr_jobs import LEASE, RunOcrJob
from .authoring.application.ocr_ports import Claim, OcrProvider, OcrWork, Parser
from .authoring.domain.ocr import ErrorCode, OcrError
from .authoring.infrastructure.answer_keys import PostgresAnswerKeys
from .authoring.infrastructure.gemini import GeminiParser
from .authoring.infrastructure.mineru import MineruOcrProvider
from .authoring.infrastructure.ocr_jobs import PostgresClaimedJob, claim_job, settle_job
from .authoring.infrastructure.pdf_lines import pdf_lines
from .authoring.infrastructure.tests import PostgresTests
from .shared.application.files import FileStore
from .shared.domain.clock import Clock
from .shared.domain.jobs import IDLE_SECONDS, after_failure
from .shared.infrastructure.db import Pool, open_pool, with_identity
from .shared.infrastructure.gemini import DEFAULT_MODEL
from .shared.infrastructure.logs import quiet_http_logs
from .shared.infrastructure.storage import S3_NAMES, create_store
from .tutoring.application.explanations import LEASE as EXPLAIN_LEASE
from .tutoring.application.explanations import WriteExplanations
from .tutoring.application.ports import Claim as ExplainClaim
from .tutoring.application.ports import Llm
from .tutoring.infrastructure import explanations, llm

log = logging.getLogger("npa.ocr")
explain_log = logging.getLogger("npa.explain")

REQUIRED = ("DATABASE_URL", *S3_NAMES, "GEMINI_API_KEY")
OCR_FOLDER = Path(__file__).resolve().parents[2] / "ocr"  # DEV/ocr


def run_once(
    pool: Pool,
    store: FileStore,
    provider: OcrProvider | None,
    now: Clock,
    parser: Parser | None = None,
) -> bool:
    """Handles at most one OCR job. Returns False when nothing was claimable.

    Without a `provider` scans and key files stay in the queue, untouched.
    """

    @contextmanager
    def begin(job: Claim) -> Iterator[OcrWork]:
        with with_identity(pool, job.identity) as tx:
            yield OcrWork(
                job=PostgresClaimedJob(tx, job), tests=PostgresTests(tx), keys=PostgresAnswerKeys(tx)
            )

    started = now()
    with pool.connection() as conn:
        job = claim_job(conn, started, started + LEASE, scans=provider is not None)
    if job is None:
        return False
    code: ErrorCode | None = None
    try:
        RunOcrJob(begin, store, provider, parser, pdf_lines, now)(job)
    except OcrError as err:
        code = err.code
    except Exception:  # Exception text can hold URLs or OCR content, so it is dropped.
        code = "provider_error"
    if code is not None:
        failed_at = now()
        state, retry_at = after_failure(job.attempts, code, failed_at)
        with pool.connection() as conn:
            settle_job(conn, job, state, code, retry_at, failed_at)
        log.warning("OCR job %s: %s", job.id, code)
    return True


def install_stop_handlers(stop: threading.Event) -> None:
    def request_stop(_signal: int, _frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)


def run_loop(
    pool: Pool,
    store: FileStore,
    provider: OcrProvider | None,
    stop: threading.Event,
    now: Clock,
    parser: Parser | None = None,
) -> None:
    """Runs jobs until `stop` is set. A job in progress finishes first."""
    while not stop.is_set():
        try:
            worked = run_once(pool, store, provider, now, parser)
        except Exception as err:
            log.error("OCR worker loop error: %s", type(err).__name__)
            worked = False
        if not worked:
            stop.wait(IDLE_SECONDS)


def explain_once(pool: Pool, llm: Llm, now: Clock, again: Llm | None = None) -> bool:
    """Handles at most one explanation job. Returns False when nothing was claimable.

    `again` is asked for the questions that the reply of `llm` lacks, or `llm` itself without it.
    """

    @contextmanager
    def begin(job: ExplainClaim) -> Iterator[explanations.PostgresClaimedJob]:
        with with_identity(pool, job.identity) as tx:
            yield explanations.PostgresClaimedJob(tx, job)

    def give_back(
        job: ExplainClaim, state: str, code: str, retry_at: datetime | None, failed_at: datetime
    ) -> None:
        with pool.connection() as conn:
            explanations.give_back_job(conn, job, state, code, retry_at, failed_at)

    started = now()
    with pool.connection() as conn:
        job = explanations.claim_job(conn, started, started + EXPLAIN_LEASE)
    if job is None:
        return False
    WriteExplanations(begin, give_back, llm, again or llm, now)(job)
    return True


def explain_loop(pool: Pool, llm: Llm, stop: threading.Event, now: Clock, again: Llm | None = None) -> None:
    """Runs explanation jobs until `stop` is set."""
    while not stop.is_set():
        try:
            worked = explain_once(pool, llm, now, again)
        except Exception as err:
            explain_log.error("explain worker loop error: %s", type(err).__name__)
            worked = False
        if not worked:
            stop.wait(IDLE_SECONDS)


def mineru_provider() -> MineruOcrProvider:
    command = [str(OCR_FOLDER / ".venv/bin/python"), str(OCR_FOLDER / "read.py")]
    return MineruOcrProvider(command, OCR_FOLDER / "home")


def main() -> None:
    values = {name: os.environ.get(name, "") for name in REQUIRED}
    missing = [name for name, value in values.items() if not value]
    if missing:
        sys.exit(f"Missing required setting: {', '.join(missing)}")
    logging.basicConfig(level=logging.INFO)
    quiet_http_logs()
    stop = threading.Event()
    install_stop_handlers(stop)
    store = create_store()
    if store is None:
        sys.exit("Storage settings are incomplete")
    mineru = mineru_provider()
    provider = mineru if mineru.check() else None
    if provider is None:
        log.warning(
            "MinerU or its models are not installed, so only PDFs with a text layer are read, and scans and"
            " key files wait: see 'Read scans on this machine' in DEV/README.md"
        )

    explains = os.environ.get("AI_EXPLANATIONS") == "1"
    explain_log.info("AI explanations are %s (AI_EXPLANATIONS)", "on" if explains else "off")
    pool = open_pool(values["DATABASE_URL"], max_size=4)
    clock = lambda: datetime.now(UTC)  # noqa: E731
    try:
        with httpx.Client(follow_redirects=False) as client:
            model = os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL
            parser = GeminiParser(values["GEMINI_API_KEY"], client, model)
            # Groq goes first. What its reply lacks, Gemini writes.
            again = llm.gemini(values["GEMINI_API_KEY"], client, model)
            explainer = threading.Thread(
                target=explain_loop, args=(pool, llm.from_env(client), stop, clock, again), daemon=True
            )
            if explains:  # off: jobs that already wait stay where they are
                explainer.start()
            run_loop(pool, store, provider, stop, clock, parser=parser)
            if explains:
                explainer.join(timeout=30)
    finally:
        pool.close()
