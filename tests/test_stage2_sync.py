import sqlite3
from contextlib import closing

from app.stage2_sync import Stage2Store
from app.stage2_sync import AsanaPlateSyncer, fetch_asana_tasks


def test_stage2_store_initializes_and_replaces_read_only_cache(tmp_path):
    database = tmp_path / "stage2.sqlite3"
    store = Stage2Store(database)
    store.initialize()

    store.replace_print_catalog([{
        "canonical_key": "GAMEUNIT::plate",
        "game": "Game",
        "unit": "Unit",
        "plate_name": "plate",
        "est_hours": 3.5,
        "raw_name": "[Game][Unit] - [Plate]",
    }], unmatched=["unmatched plate name"])
    store.replace_asana_tasks([{
        "gid": "123",
        "canonical_key": "GAMEUNIT::plate",
        "name": "[Game][Unit] - [Plate]",
        "completed": False,
        "due_on": "2026-12-08",
        "gate_due_on": "2026-12-10",
        "est_hours": 3.5,
        "assigned_printer": "Printer 1",
        "permalink_url": "https://app.asana.example/0/123",
    }])

    with closing(sqlite3.connect(database)) as connection:
        catalog = connection.execute(
            "SELECT canonical_key, est_hours FROM print_db_catalog"
        ).fetchone()
        task = connection.execute(
            "SELECT canonical_key, gate_due_on, completed, assigned_printer "
            "FROM asana_plate_tasks"
        ).fetchone()
        unmatched = connection.execute(
            "SELECT raw_name FROM print_db_unmatched"
        ).fetchone()

    assert catalog == ("GAMEUNIT::plate", 3.5)
    assert task == ("GAMEUNIT::plate", "2026-12-10", 0, "Printer 1")
    assert unmatched == ("unmatched plate name",)


def test_asana_sync_reads_custom_printer_assignment(monkeypatch, tmp_path):
    class CaptureStore:
        records = None

        def replace_asana_tasks(self, records):
            self.records = records

    monkeypatch.setattr(
        "app.stage2_sync.fetch_asana_tasks",
        lambda project_gid, read_pat: [{
            "gid": "task-1",
            "name": "G12U1 - Plate A",
            "custom_fields": [{
                "name": "Assigned Printer",
                "text_value": "Printer 1",
            }],
        }],
    )
    store = CaptureStore()
    syncer = AsanaPlateSyncer(store)
    syncer.project_gid = "project"
    syncer.read_pat = "read-only-token"

    assert syncer.sync_once() == 1
    assert store.records[0]["assigned_printer"] == "Printer 1"
    assert store.records[0]["canonical_key"] == "G12U1::PLATE_A"


def test_asana_task_fetch_follows_all_pages(monkeypatch):
    requested_urls = []
    responses = [
        {"data": [{"gid": "first"}], "next_page": {"offset": "page-2"}},
        {"data": [{"gid": "second"}], "next_page": None},
    ]

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            import json

            return json.dumps(self.payload).encode("utf-8")

    def fake_urlopen(request, timeout):
        requested_urls.append(request.full_url)
        assert timeout == 20
        return Response(responses.pop(0))

    monkeypatch.setattr("app.stage2_sync.urllib.request.urlopen", fake_urlopen)

    tasks = fetch_asana_tasks("project", "read-only-token")

    assert [task["gid"] for task in tasks] == ["first", "second"]
    assert "offset=page-2" in requested_urls[1]
