
from __future__ import annotations

import queue
import threading
from typing import Callable, Optional

import structlog

logger = structlog.get_logger(__name__)

QUEUE_CAPACITY: int = 8
DRAIN_TIMEOUT: float = 10.0


class ShadowWorker:

    def __init__(self, capacity: int = QUEUE_CAPACITY) -> None:
        self._jobs: "queue.Queue[Callable[[], None]]" = queue.Queue(maxsize=capacity)
        self._thread: Optional[threading.Thread] = None
        self._start_lock = threading.Lock()

    def submit(self, job: Callable[[], None]) -> bool:
        self._ensure_started()
        try:
            self._jobs.put_nowait(job)
        except queue.Full:
            return False
        return True

    def drain(self, timeout: float = DRAIN_TIMEOUT) -> bool:
        done = threading.Event()
        threading.Thread(target=lambda: (self._jobs.join(), done.set()), daemon=True).start()
        return done.wait(timeout)

    def _ensure_started(self) -> None:
        with self._start_lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="reader-shadow", daemon=True)
                self._thread.start()

    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            try:
                job()
            except Exception as exc:  # noqa: BLE001
                logger.warning("timeline_reader_shadow_job_failed", error=type(exc).__name__)
            finally:
                self._jobs.task_done()


WORKER = ShadowWorker()
