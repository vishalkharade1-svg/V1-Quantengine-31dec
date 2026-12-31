"""Bounded public-quote polling for active PAPER positions."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
from threading import Event, Lock, Thread
import time


log = logging.getLogger(__name__)


class PaperPositionMonitor:
    def __init__(self, runtimes, *, interval_seconds=2.0, workers=4):
        if interval_seconds <= 0 or workers < 1:
            raise ValueError("invalid PAPER position monitor configuration")
        self._runtimes = runtimes
        self.interval_seconds = float(interval_seconds)
        self.workers = int(workers)
        self._stop = Event()
        self._lock = Lock()
        self._thread = None
        self._last_poll = None
        self._errors = 0

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = Thread(target=self._run, name="paper-position-quotes", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=20)
            if thread.is_alive():
                raise RuntimeError("PAPER position quote monitor did not stop")

    def status(self):
        with self._lock:
            return {"running": bool(self._thread and self._thread.is_alive()),
                    "interval_seconds": self.interval_seconds, "workers": self.workers,
                    "last_poll_at": self._last_poll, "errors": self._errors}

    def _run(self):
        with ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="paper-quote") as pool:
            while not self._stop.is_set():
                started = time.monotonic()
                try:
                    runtimes = tuple(self._runtimes())
                    active = []
                    for runtime in runtimes:
                        predicate = getattr(runtime, "has_open_position_for_quote", None)
                        if callable(predicate) and not predicate():
                            continue
                        active.append(runtime)
                    futures = [pool.submit(runtime.poll_position_quote) for runtime in active]
                    for future in as_completed(futures):
                        if self._stop.is_set():
                            for pending in futures:
                                pending.cancel()
                            break
                        try:
                            future.result()
                        except Exception:
                            with self._lock:
                                self._errors += 1
                            log.exception("PAPER position quote processing failed")
                    with self._lock:
                        self._last_poll = time.time()
                except Exception:
                    with self._lock:
                        self._errors += 1
                    log.exception("PAPER position quote monitor cycle failed")
                self._stop.wait(max(0.0, self.interval_seconds - (time.monotonic() - started)))
