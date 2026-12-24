"""Settles overdue attempts in the background, so one is graded even when the student never comes back."""

import logging
import threading
from collections.abc import Callable

log = logging.getLogger("npa.grading")
SWEEP_SECONDS = 5


class SweepThread(threading.Thread):
    def __init__(self, sweep: Callable[[], int], interval: float = SWEEP_SECONDS) -> None:
        super().__init__(name="attempt-sweep", daemon=True)
        self._sweep = sweep
        self._interval = interval
        self._halt = threading.Event()

    def run(self) -> None:
        while not self._halt.wait(self._interval):
            try:
                self._sweep()
            except Exception as err:
                log.error("sweep round failed error=%s", type(err).__name__)

    def stop(self) -> None:
        self._halt.set()
        if self.is_alive():
            self.join(timeout=30)
