"""Single sequential camera worker with bounded RAM-only last-image caching."""
import hashlib
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Event, RLock, Thread

from app.bambu_camera import CameraError, capture_snapshot

logger = logging.getLogger(__name__)
ACTIVE_STATES = frozenset({"printing", "paused", "error", "hms_error", "finished"})


@dataclass(frozen=True)
class Snapshot:
    jpeg: bytes
    captured_at: datetime
    etag: str


class SnapshotCache:
    def __init__(self, max_bytes=12 * 1024 * 1024):
        self.max_bytes = max_bytes
        self._images = OrderedDict()
        self._errors = {}
        self._bytes = 0
        self._lock = RLock()

    def put(self, printer_id, jpeg, captured_at=None):
        if len(jpeg) > self.max_bytes:
            raise CameraError("cache_limit")
        image = Snapshot(jpeg, captured_at or datetime.now(timezone.utc), hashlib.sha256(jpeg).hexdigest())
        with self._lock:
            previous = self._images.pop(printer_id, None)
            if previous:
                self._bytes -= len(previous.jpeg)
            while self._images and self._bytes + len(jpeg) > self.max_bytes:
                evicted_id, evicted = self._images.popitem(last=False)
                self._bytes -= len(evicted.jpeg)
                self._errors[evicted_id] = "cache_evicted"
            self._images[printer_id] = image
            self._bytes += len(jpeg)
            self._errors.pop(printer_id, None)

    def fail(self, printer_id, code):
        with self._lock:
            self._errors[printer_id] = code

    def get(self, printer_id):
        with self._lock:
            return self._images.get(printer_id)

    def discard(self, printer_id):
        with self._lock:
            image = self._images.pop(printer_id, None)
            if image:
                self._bytes -= len(image.jpeg)
            self._errors.pop(printer_id, None)

    def metadata(self, printer_id, stale_after_seconds):
        with self._lock:
            image = self._images.get(printer_id)
            error = self._errors.get(printer_id)
        age = (
            max(0, int((datetime.now(timezone.utc) - image.captured_at).total_seconds()))
            if image else None
        )
        return {
            "available": image is not None,
            "captured_at": image.captured_at.isoformat() if image else None,
            "age_seconds": age,
            "stale": bool(image and (error or age >= stale_after_seconds)),
            "last_error": error,
        }


class SnapshotWorker:
    def __init__(self, printers, status_of, cache=None, capture=capture_snapshot,
                 interval_seconds=15, completion_store=None):
        self.printers = tuple(printers)
        self.status_of = status_of
        self.cache = cache if cache is not None else SnapshotCache()
        self.completion_cache = SnapshotCache()
        self.completion_store = completion_store
        self._last_prune = time.monotonic()
        self.capture = capture
        self.interval_seconds = interval_seconds
        self.stale_after_seconds = max(60, len(self.printers) * interval_seconds * 2)
        self._cursor = 0
        self._failures = {}
        self._cooldowns = {}
        self._completed_jobs = {}
        self._job_keys = {}
        self._stop = Event()
        self._thread = None

    def capture_next(self):
        """Try at most one eligible printer per turn, never parallel camera sessions."""
        for _ in self.printers:
            if self._stop.is_set():
                return
            printer = self.printers[self._cursor]
            self._cursor = (self._cursor + 1) % len(self.printers)
            printer_id = printer["id"]
            status = self.status_of(printer)
            try:
                job_key = self._completion_key(printer_id, status)
            except CameraError:
                logger.error("Completion photo identity lookup failed for printer %s", printer_id)
                self.cache.fail(printer_id, "completion_storage_failed")
                continue
            previous_key = self._job_keys.get(printer_id)
            if previous_key != job_key or status.get("state") in ("printing", "paused"):
                self._completed_jobs.pop(printer_id, None)
                self.completion_cache.discard(previous_key or job_key)
            self._job_keys[printer_id] = job_key
            if (
                status.get("is_down") or not status.get("online")
                or status.get("state") not in ACTIVE_STATES
                or self._cooldowns.get(printer_id, 0) > time.monotonic()
            ):
                continue
            finished = status.get("state") == "finished"
            if finished and self.completion_store is not None and job_key[1] is None:
                if self.completion_cache.metadata(job_key, self.stale_after_seconds)["last_error"] is None:
                    logger.warning("Completion photo waiting for recorded print identity (printer %s)", printer_id)
                self.completion_cache.fail(job_key, "completion_identity_unavailable")
                continue
            if finished and (
                not job_key[1] or self._completed_jobs.get(printer_id) == job_key[1]
            ):
                continue
            try:
                if finished and self.completion_store is not None:
                    saved = self.completion_store.get(printer_id, job_key[1])
                    if saved is not None:
                        self.completion_cache.put(job_key, saved.jpeg, saved.captured_at)
                        self._completed_jobs[printer_id] = job_key[1]
                        continue
                pending = self.completion_cache.get(job_key) if finished else None
                jpeg = pending.jpeg if pending else self.capture(printer)
                self.cache.put(printer_id, jpeg)
                if finished:
                    current = self.status_of(printer)
                    if (
                        current.get("state") == "finished"
                        and self._completion_key(printer_id, current) == job_key
                    ):
                        if pending is None:
                            self.completion_cache.put(job_key, jpeg)
                        if self.completion_store is not None:
                            self.completion_store.save(
                                printer_id, job_key[1], self.completion_cache.get(job_key)
                            )
                            if pending is not None:
                                self.completion_cache.put(job_key, pending.jpeg, pending.captured_at)
                        self._completed_jobs[printer_id] = job_key[1]
            except CameraError as error:
                code = str(error)
                self.cache.fail(printer_id, code)
                if finished:
                    self.completion_cache.fail(job_key, code)
                failures = self._failures.get(printer_id, 0) + 1
                self._failures[printer_id] = failures
                if failures >= 3:
                    self._cooldowns[printer_id] = time.monotonic() + 300
                    self._failures[printer_id] = 0
                logger.warning("Camera snapshot failed for printer %s (%s)", printer_id, code)
            else:
                self._failures.pop(printer_id, None)
                self._cooldowns.pop(printer_id, None)
            return

    def _completion_key(self, printer_id, status):
        job = status.get("job_name", "")
        if self.completion_store is not None and status.get("state") == "finished":
            return (printer_id, self.completion_store.run_id(printer_id, job))
        return (printer_id, job)

    def image_for(self, printer_id, status):
        if status.get("state") == "finished":
            key = self._completion_key(printer_id, status)
            image = self.completion_cache.get(key)
            if image is None and self.completion_store is not None and key[1] is not None:
                image = self.completion_store.get(printer_id, key[1])
                if image:
                    self.completion_cache.put(key, image.jpeg, image.captured_at)
            return image
        return self.cache.get(printer_id)

    def metadata(self, printer_id, status):
        if status.get("state") == "finished":
            try:
                key = self._completion_key(printer_id, status)
                self.image_for(printer_id, status)
                metadata = self.completion_cache.metadata(key, self.stale_after_seconds)
            except CameraError:
                logger.error("Completion photo read failed for printer %s", printer_id)
                metadata = {
                    "available": False, "captured_at": None, "age_seconds": None,
                    "stale": False, "last_error": "completion_storage_failed",
                }
            metadata["kind"] = "completion"
        else:
            metadata = self.cache.metadata(printer_id, self.stale_after_seconds)
            metadata["kind"] = "live"
        if metadata["available"] and (not status.get("online") or status.get("is_down")):
            metadata["stale"] = True
        return metadata

    def _run(self):
        while not self._stop.is_set():
            if self.completion_store is not None and time.monotonic() - self._last_prune >= 86400:
                try:
                    self.completion_store.prune()
                except CameraError:
                    logger.error("Completion photo retention cleanup failed")
                self._last_prune = time.monotonic()
            self.capture_next()
            self._stop.wait(self.interval_seconds)

    def start(self):
        if self._thread is not None:
            raise RuntimeError("Snapshot worker already started")
        self._thread = Thread(target=self._run, name="camera-snapshots", daemon=False)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=8)
            if self._thread.is_alive():
                logger.error("Snapshot worker did not stop within its shutdown deadline")
