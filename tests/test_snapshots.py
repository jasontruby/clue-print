import io
import struct
import subprocess
import sqlite3
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import MagicMock

import pytest
from PIL import Image

from api import status_api
from app import bambu_camera
from app.bambu_camera import CameraError, normalize_snapshot
from app.snapshot_worker import SnapshotCache, SnapshotWorker
from app.completion_photos import CompletionPhotoStore
from app.history_store import SCHEMA


def jpeg(size=(1280, 720)):
    output = io.BytesIO()
    Image.new("RGB", size, (240, 80, 20)).save(output, format="JPEG")
    return output.getvalue()


@pytest.mark.parametrize("size", [(1280, 720), (640, 480), (480, 640)])
def test_all_snapshots_are_exactly_640_by_360_without_cropping(size):
    result = normalize_snapshot(jpeg(size))
    with Image.open(io.BytesIO(result)) as image:
        assert image.size == (640, 360)
        assert image.format == "JPEG"
        assert image.getpixel((320, 180))[0] > 200
        if size[0] / size[1] < 16 / 9:
            assert image.getpixel((0, 180))[0] < 40


@pytest.mark.parametrize("data", [b"", b"not a jpeg", b"\xff\xd8bad\xff\xd9"])
def test_invalid_images_are_rejected(data):
    with pytest.raises(CameraError, match="invalid_frame"):
        normalize_snapshot(data)


def test_p1s_auth_and_fragmented_jpeg_read(monkeypatch):
    frame = jpeg()
    response = bytearray(struct.pack("<IIII", len(frame), 0, 1, 0) + frame)
    timeouts = []
    auth = []

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def settimeout(self, value):
            timeouts.append(value)

        def sendall(self, data):
            auth.append(data)

        def recv(self, size):
            chunk = bytes(response[:min(size, 7)])
            del response[:len(chunk)]
            return chunk

    stream = Stream()
    context = MagicMock()
    context.wrap_socket.return_value = stream
    monkeypatch.setattr(bambu_camera.ssl, "SSLContext", lambda _: context)
    monkeypatch.setattr(bambu_camera.socket, "create_connection", lambda *a, **k: stream)
    monkeypatch.setattr(bambu_camera.time, "monotonic", lambda: 0)

    assert bambu_camera._capture_tls("192.0.2.1", "DUMMY001") == frame
    assert len(auth[0]) == 80
    assert struct.unpack("<IIII", auth[0][:16]) == (0x40, 0x3000, 0, 0)
    assert auth[0][16:48].rstrip(b"\x00") == b"bblp"
    assert auth[0][48:].rstrip(b"\x00") == b"DUMMY001"
    assert all(0 < timeout <= 4 for timeout in timeouts)


def test_frame_reader_rejects_closed_socket_and_expired_deadline(monkeypatch):
    stream = MagicMock()
    stream.recv.return_value = b""
    monkeypatch.setattr(bambu_camera.time, "monotonic", lambda: 0)
    with pytest.raises(CameraError, match="incomplete_frame"):
        bambu_camera._read_exact(stream, 16, 4)
    monkeypatch.setattr(bambu_camera.time, "monotonic", lambda: 5)
    with pytest.raises(CameraError, match="timeout"):
        bambu_camera._read_exact(stream, 16, 4)


def test_rtsps_capture_is_bounded_and_discards_sensitive_stderr(monkeypatch):
    frame = jpeg()
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0, stdout=frame)

    monkeypatch.setattr(bambu_camera.subprocess, "run", run)
    assert bambu_camera._capture_rtsps("192.0.2.2", "DUMMY002") == frame
    args, options = calls[0]
    assert options["timeout"] == 5.5
    assert options["stderr"] == subprocess.DEVNULL
    assert args[args.index("-frames:v") + 1] == "1"
    assert args[-1] == "pipe:1"

    def fail(args, **kwargs):
        raise subprocess.TimeoutExpired(args, 5.5, stderr=b"SECRET_URL")

    monkeypatch.setattr(bambu_camera.subprocess, "run", fail)
    with pytest.raises(CameraError) as error:
        bambu_camera.capture_snapshot({"model": "X1E", "ip": "192.0.2.2", "access_code": "SECRET"})
    assert str(error.value) == "timeout"
    assert error.value.__cause__ is None


def test_cache_retains_last_image_on_failure_and_enforces_ram_limit():
    cache = SnapshotCache(max_bytes=8)
    cache.put(1, b"image1")
    image = cache.get(1)
    cache.fail(1, "timeout")
    assert cache.get(1) is image
    assert cache.metadata(1, 120)["stale"] is True
    cache.put(2, b"image2")
    assert cache.get(1) is None
    assert cache.metadata(1, 120)["last_error"] == "cache_evicted"
    assert cache.get(2).jpeg == b"image2"


def test_worker_round_robin_skips_down_offline_and_idle():
    printers = [{"id": index} for index in range(1, 6)]
    states = {
        1: {"online": True, "state": "printing"},
        2: {"online": True, "state": "printing", "is_down": True},
        3: {"online": False, "state": "printing"},
        4: {"online": True, "state": "idle"},
        5: {"online": True, "state": "paused"},
    }
    captured = []

    def capture(printer):
        captured.append(printer["id"])
        return b"image"

    worker = SnapshotWorker(printers, lambda p: states[p["id"]], capture=capture)
    for _ in range(4):
        worker.capture_next()
    assert captured == [1, 5, 1, 5]


def test_worker_three_failures_cool_down_and_keep_previous_image(monkeypatch, caplog):
    def capture(printer):
        raise CameraError("timeout")

    monkeypatch.setattr("app.snapshot_worker.time.monotonic", lambda: 10)
    worker = SnapshotWorker(
        [{"id": 1}],
        lambda p: {"online": True, "state": "printing"},
        capture=capture,
    )
    worker.cache.put(1, b"previous")
    for _ in range(4):
        worker.capture_next()
    assert len(caplog.records) == 3
    assert worker._cooldowns[1] == 310
    assert worker.cache.get(1).jpeg == b"previous"


def test_completion_uses_only_first_successful_finished_image():
    status = {"online": True, "state": "printing", "job_name": "plate"}
    counter = []

    def capture(printer):
        counter.append(1)
        return str(len(counter)).encode()

    worker = SnapshotWorker([{"id": 1}], lambda p: status, capture=capture)
    worker.capture_next()
    status["state"] = "finished"
    assert worker.image_for(1, status) is None  # Never substitute the running image.
    worker.capture_next()
    worker.capture_next()
    assert worker.image_for(1, status).jpeg == b"2"
    assert len(counter) == 2
    status["state"] = "printing"
    worker.capture_next()
    status["state"] = "finished"  # Same filename, a new observed run.
    assert worker.image_for(1, status) is None
    worker.capture_next()
    assert worker.image_for(1, status).jpeg == b"4"


def test_failed_completion_has_no_image_even_with_live_cache():
    def capture(printer):
        raise CameraError("timeout")

    status = {"online": True, "state": "finished", "job_name": "new-job"}
    worker = SnapshotWorker([{"id": 1}], lambda p: status, capture=capture)
    worker.cache.put(1, b"previous-job")
    worker.capture_next()
    assert worker.image_for(1, status) is None
    assert worker.metadata(1, status)["last_error"] == "timeout"


def test_completion_is_not_saved_if_another_run_starts_during_capture():
    status = {"online": True, "state": "finished", "job_name": "plate"}

    def capture(printer):
        status["state"] = "printing"
        return b"new-running-image"

    worker = SnapshotWorker([{"id": 1}], lambda p: dict(status), capture=capture)
    worker.capture_next()
    assert worker.completion_cache.get((1, "plate")) is None
    assert worker._completed_jobs == {}


def test_worker_stops_without_waiting_for_poll_interval():
    captured = Event()

    def capture(printer):
        captured.set()
        return b"image"

    worker = SnapshotWorker(
        [{"id": 1}], lambda p: {"online": True, "state": "printing"},
        capture=capture, interval_seconds=300,
    )
    worker.start()
    try:
        assert captured.wait(timeout=2)
    finally:
        worker.stop()
    assert not worker._thread.is_alive()


def test_camera_disabled_starts_no_worker(monkeypatch):
    monkeypatch.setenv("ENABLE_CAMERA_SNAPSHOTS", "false")
    for name in ("ACTIVE_DOWN_SHEET_ID", "DRIVE_PRINT_DB_SHEET_ID", "ASANA_PROJECT_GID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(status_api, "load_config", lambda: [])
    monkeypatch.setattr(status_api, "HistoryStore", lambda **kwargs: MagicMock())
    monkeypatch.setattr(status_api, "Stage2Store", lambda *args: MagicMock())
    worker_constructor = MagicMock(side_effect=AssertionError("Disabled worker constructed"))
    monkeypatch.setattr(status_api, "SnapshotWorker", worker_constructor)
    monkeypatch.setattr(status_api, "snapshot_worker", None)
    status_api.initialize_status_api()
    assert status_api.snapshot_worker is None
    assert status_api.app.test_client().get("/api/printers/1/snapshot.jpg").status_code == 404
    worker_constructor.assert_not_called()


def test_snapshot_route_jpeg_etag_age_and_completion_placeholder(monkeypatch):
    printer = {
        "id": 1, "name": "Canary", "model": "P1S", "ip": "192.0.2.1",
        "serial": "SECRET_SERIAL", "access_code": "SECRET_CODE",
    }
    monkeypatch.setattr(status_api, "printer_configs", [printer])
    monkeypatch.setattr(status_api, "printer_status", {1: {
        "connected": True, "print_status": "RUNNING", "print_file": "plate",
        "last_updated": datetime.now(timezone.utc),
    }})
    worker = SnapshotWorker([printer], status_api._dashboard_status)
    monkeypatch.setattr(status_api, "snapshot_worker", worker)
    worker.cache.put(1, normalize_snapshot(jpeg()))
    client = status_api.app.test_client()
    response = client.get("/api/printers/1/snapshot.jpg")
    assert response.status_code == 200
    assert response.content_type == "image/jpeg"
    assert response.headers["X-Snapshot-Stale"] == "false"
    assert int(response.headers["X-Snapshot-Age-Seconds"]) >= 0
    assert client.get(
        "/api/printers/1/snapshot.jpg",
        headers={"If-None-Match": response.headers["ETag"]},
    ).status_code == 304
    assert client.post("/api/printers/1/snapshot.jpg").status_code == 405
    assert client.get("/api/printers/999/snapshot.jpg").status_code == 404
    status_response = client.get("/api/status/printers")
    assert b"SECRET" not in status_response.data
    status_api.printer_status[1]["print_status"] = "FINISH"
    assert client.get("/api/printers/1/snapshot.jpg").status_code == 404
    assert client.get("/api/status/printers").json[0]["snapshot"]["available"] is False
    status_api.printer_status[1]["print_file"] = "plate-SECRET_CODE"
    safe = status_api._dashboard_status(printer)
    worker.completion_cache.put((1, safe["job_name"]), normalize_snapshot(jpeg()))
    completed = client.get("/api/status/printers")
    assert b"SECRET_CODE" not in completed.data
    assert completed.json[0]["snapshot"]["available"] is True
    assert client.get("/api/printers/1/snapshot.jpg").status_code == 200


@pytest.fixture
def disk_photos(tmp_path):
    path = tmp_path / "history.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(SCHEMA)
    store = CompletionPhotoStore(path)
    store.initialize()

    def record(job="plate", outcome="completed"):
        with sqlite3.connect(path) as connection:
            run_id = connection.execute("""
                INSERT INTO print_runs
                (printer_id, printer_name, model, job_name, started_at, outcome)
                VALUES (1, 'Canary', 'P1S', ?, ?, ?)
            """, (job, datetime.now(timezone.utc).isoformat(), outcome)).lastrowid
            connection.execute("""
                INSERT INTO printer_state
                (printer_id, printer_name, model, online, state, job_name)
                VALUES (1, 'Canary', 'P1S', 1, 'finished', ?)
                ON CONFLICT(printer_id) DO UPDATE SET job_name=excluded.job_name
            """, (job,))
        return run_id
    return store, record


def test_completion_photo_survives_worker_restart_and_is_not_recaptured(disk_photos):
    store, record = disk_photos
    run_id = record()
    status = {"online": True, "state": "finished", "job_name": "plate"}
    calls = []

    def capture(printer):
        calls.append(1)
        return normalize_snapshot(jpeg())

    worker = SnapshotWorker([{"id": 1}], lambda p: status, capture=capture, completion_store=store)
    worker.capture_next()
    first = worker.image_for(1, status)
    assert store.get(1, run_id).jpeg == first.jpeg
    restarted = SnapshotWorker([{"id": 1}], lambda p: status, capture=capture, completion_store=store)
    assert restarted.image_for(1, status).captured_at == first.captured_at
    restarted.capture_next()
    assert len(calls) == 1
    assert restarted.image_for(1, status).etag == first.etag


def test_reused_filename_has_separate_durable_run_photo(disk_photos):
    store, record = disk_photos
    first_id = record()
    cache = SnapshotCache()
    cache.put(1, b"first")
    store.save(1, first_id, cache.get(1))
    second_id = record()
    assert store.run_id(1, "plate") == second_id
    status = {"online": True, "state": "finished", "job_name": "plate"}
    worker = SnapshotWorker([{"id": 1}], lambda p: status, capture=lambda p: b"second", completion_store=store)
    assert worker.image_for(1, status) is None
    worker.capture_next()
    assert worker.image_for(1, status).jpeg == b"second"
    assert store.get(1, first_id).jpeg == b"first"
    assert store.get(1, second_id).jpeg == b"second"


def test_disk_failure_retries_original_photo_without_recapturing(disk_photos, monkeypatch):
    store, record = disk_photos
    record()
    save = store.save
    attempts = []
    captures = []

    def fail_once(*args):
        attempts.append(1)
        if len(attempts) == 1:
            raise CameraError("completion_storage_failed")
        save(*args)

    monkeypatch.setattr(store, "save", fail_once)

    def capture(printer):
        captures.append(1)
        return b"first-photo"

    status = {"online": True, "state": "finished", "job_name": "plate"}
    worker = SnapshotWorker([{"id": 1}], lambda p: status, capture=capture, completion_store=store)
    worker.capture_next()
    assert worker.metadata(1, status)["last_error"] == "completion_storage_failed"
    original_time = worker.image_for(1, status).captured_at
    worker.capture_next()
    assert len(captures) == 1
    assert store.get(1, store.run_id(1, "plate")).captured_at == original_time
    assert worker.metadata(1, status)["last_error"] is None


def test_unrecorded_completion_never_borrows_an_old_photo(disk_photos):
    store, record = disk_photos
    record("other")
    capture = MagicMock()
    status = {"online": True, "state": "finished", "job_name": "unrecorded"}
    worker = SnapshotWorker([{"id": 1}], lambda p: status, capture=capture, completion_store=store)
    worker.capture_next()
    assert worker.image_for(1, status) is None
    assert worker.metadata(1, status)["last_error"] == "completion_identity_unavailable"
    capture.assert_not_called()


def test_photo_retention_is_30_days_and_last_50_per_printer(disk_photos):
    store, record = disk_photos
    cache = SnapshotCache()
    old_id = record()
    cache.put(1, b"old", datetime.now(timezone.utc) - timedelta(days=31))
    store.save(1, old_id, cache.get(1))
    assert store.get(1, old_id) is None
    ids = []
    for index in range(51):
        ids.append(record())
        cache.put(1, str(index).encode())
        store.save(1, ids[-1], cache.get(1))
    assert store.get(1, ids[0]) is None
    assert all(store.get(1, run_id) is not None for run_id in ids[1:])
