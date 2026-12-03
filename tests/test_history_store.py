import sqlite3
from contextlib import closing

from app.history_store import HistoryStore, backup_database, restore_database


def status(**overrides):
    value = {
        "id": 1,
        "name": "Canary Printer",
        "model": "P1S",
        "online": True,
        "state": "printing",
        "job_name": "sample-job.3mf",
        "progress_pct": 10,
        "remaining_mins": 20,
        "nozzle_temp": 210,
        "nozzle_target": 220,
        "bed_temp": 60,
        "bed_target": 60,
        "ams_slots": [{"type": "PLA", "color": "FFFFFF"}],
    }
    value.update(overrides)
    return value


def wait_for_writes(store):
    store._queue.join()


def test_history_records_print_lifecycle_and_survives_restart(tmp_path):
    database = tmp_path / "data" / "history.sqlite3"
    store = HistoryStore(database, active_sample_seconds=3600)
    assert store.start()
    try:
        store.submit(status())
        wait_for_writes(store)
        store.submit(status(state="paused", progress_pct=35))
        wait_for_writes(store)
        store.submit(status(state="finished", progress_pct=100, remaining_mins=0))
        wait_for_writes(store)

        result = store.list_runs(query="sample-job", limit=10)
        assert result["total"] == 1
        run = result["items"][0]
        assert run["outcome"] == "completed"
        assert run["last_progress_pct"] == 100

        samples = store.list_samples(run["id"])
        assert [sample["state"] for sample in samples] == [
            "printing", "paused", "finished"
        ]
        events = store.list_events(printer_id=1, limit=10)
        assert {event["event_type"] for event in events["items"]} >= {
            "online", "print_started", "paused", "print_completed"
        }
    finally:
        store.close()

    restarted = HistoryStore(database)
    assert restarted.start()
    try:
        assert restarted.list_runs()["total"] == 1
        restarted.submit(status(state="idle", job_name="", progress_pct=0))
        wait_for_writes(restarted)
        assert restarted.list_runs()["total"] == 1
    finally:
        restarted.close()


def test_history_sampling_is_rate_limited_but_records_state_changes(tmp_path):
    store = HistoryStore(tmp_path / "history.sqlite3", active_sample_seconds=3600)
    assert store.start()
    try:
        store.submit(status(progress_pct=10))
        wait_for_writes(store)
        store.submit(status(progress_pct=11, nozzle_temp=211))
        wait_for_writes(store)
        store.submit(status(state="paused", progress_pct=11))
        wait_for_writes(store)

        result = store.list_runs()
        samples = store.list_samples(result["items"][0]["id"])
        assert len(samples) == 2
        assert samples[-1]["state"] == "paused"
    finally:
        store.close()


def test_active_print_run_continues_across_process_restart(tmp_path):
    database = tmp_path / "history.sqlite3"
    first = HistoryStore(database)
    assert first.start()
    first.submit(status(progress_pct=42))
    wait_for_writes(first)
    first.close()

    restarted = HistoryStore(database)
    assert restarted.start()
    try:
        restarted.submit(status(progress_pct=44))
        wait_for_writes(restarted)
        runs = restarted.list_runs()["items"]
        assert len(runs) == 1
        assert runs[0]["outcome"] == "in_progress"
        assert runs[0]["last_progress_pct"] == 44
    finally:
        restarted.close()


def test_history_search_escapes_wildcards_and_paginates(tmp_path):
    store = HistoryStore(tmp_path / "history.sqlite3")
    assert store.start()
    try:
        store.submit(status(job_name="batch%_one.3mf"))
        wait_for_writes(store)
        store.submit(status(id=2, name="Second printer", job_name="ordinary.3mf"))
        wait_for_writes(store)

        exact = store.list_runs(query="%_one")
        assert exact["total"] == 1
        page = store.list_runs(limit=1, offset=1)
        assert page["total"] == 2
        assert len(page["items"]) == 1
    finally:
        store.close()


def test_history_backup_is_consistent_and_rejects_live_database_target(tmp_path):
    database = tmp_path / "history.sqlite3"
    backup = tmp_path / "backups" / "history-copy.sqlite3"
    restored = tmp_path / "restored" / "history.sqlite3"
    store = HistoryStore(database)
    assert store.start()
    store.submit(status())
    wait_for_writes(store)
    store.close()

    backup_database(database, backup)
    with closing(sqlite3.connect(backup)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT COUNT(*) FROM print_runs").fetchone()[0] == 1

    replacement = HistoryStore(restored)
    assert replacement.start()
    replacement.submit(status(id=2, name="Other printer"))
    wait_for_writes(replacement)
    replacement.close()

    restore_database(backup, restored)
    with closing(sqlite3.connect(restored)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT COUNT(*) FROM print_runs").fetchone()[0] == 1

    invalid_backup = tmp_path / "backups" / "invalid.sqlite3"
    invalid_backup.write_bytes(b"not a SQLite database")
    try:
        restore_database(invalid_backup, database)
    except sqlite3.DatabaseError:
        pass
    else:
        raise AssertionError("A corrupt backup must not replace the live database")
    assert not database.with_name(database.name + ".restore.tmp").exists()
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM print_runs").fetchone()[0] == 1

    try:
        backup_database(database, database)
    except ValueError as error:
        assert "must differ" in str(error)
    else:
        raise AssertionError("A backup must not overwrite the live history database")

    try:
        restore_database(backup, backup)
    except ValueError as error:
        assert "must differ" in str(error)
    else:
        raise AssertionError("A restore must not replace its own source backup")
