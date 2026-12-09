from datetime import date, datetime, timedelta, timezone

from api import status_api
from app.schedule_view import build_schedule_view
from app.stage2_sync import Stage2Store


EST = timezone(timedelta(hours=-5))


def _seed_store(path):
    store = Stage2Store(path)
    store.initialize()
    store.replace_print_catalog(
        [
            {
                "canonical_key": "G12U1::ALPHA",
                "game": "G12",
                "unit": "U1",
                "plate_name": "ALPHA",
                "est_hours": 2.0,
            },
            {
                "canonical_key": "G12U1::WAIT",
                "game": "G12",
                "unit": "U1",
                "plate_name": "WAIT",
                "est_hours": 4.0,
            },
            {
                "canonical_key": "G12U1::DOWN",
                "game": "G12",
                "unit": "U1",
                "plate_name": "DOWN",
                "est_hours": 3.0,
            },
        ],
        unmatched=["Random Print Job"],
    )
    store.replace_asana_tasks(
        [
            {
                "gid": "assigned",
                "canonical_key": "G12U1::ALPHA",
                "name": "G12U1 - Alpha",
                "gate_due_on": "2026-12-08",
                "assigned_printer": "Printer 1",
                "permalink_url": "https://app.asana.com/0/assigned",
            },
            {
                "gid": "unassigned",
                "canonical_key": "G12U1::WAIT",
                "name": "G12U1 - Wait",
                "gate_due_on": "2026-12-08",
            },
            {
                "gid": "down",
                "canonical_key": "G12U1::DOWN",
                "name": "G12U1 - Down",
                "gate_due_on": "2026-12-08",
                "assigned_printer": "Printer 2",
            },
            {
                "gid": "invalid",
                "canonical_key": None,
                "name": "Random Print Job",
                "gate_due_on": "2026-12-08",
            },
        ]
    )
    return store


def _printers():
    return [
        {
            "id": 1,
            "name": "Printer 1",
            "model": "P1S",
            "state": "idle",
            "online": True,
            "is_down": False,
        },
        {
            "id": 2,
            "name": "Printer 2",
            "model": "X1C",
            "state": "offline",
            "online": False,
            "is_down": True,
        },
    ]


def test_schedule_view_builds_queues_capacity_and_backlog(tmp_path):
    database = tmp_path / "schedule.sqlite3"
    _seed_store(database)
    now = datetime(2026, 12, 7, 9, 30, tzinfo=EST)

    result = build_schedule_view(
        database,
        _printers(),
        {},
        now=now,
        horizon_days=2,
    )

    assert result["active_printer_count"] == 1
    assert result["totals"]["scheduled_tasks"] == 1
    assert result["capacity"][0]["available_hours"] == 16.5
    assert result["queues"][0]["tasks"][0]["id"] == "assigned"
    assert {item["kind"] for item in result["backlog"]} == {
        "unassigned_task",
        "blocked_task",
        "unmatched_task",
        "unmatched_catalog",
    }
    assert next(item for item in result["gate_risks"] if item["gate_due_on"] == "2026-12-08")[
        "unassigned_hours"
    ] == 7.0


def test_schedule_api_is_read_only_and_validates_horizon(tmp_path, monkeypatch):
    database = tmp_path / "schedule-api.sqlite3"
    monkeypatch.setattr(status_api, "stage2_store", _seed_store(database))
    monkeypatch.setattr(status_api, "printer_configs", _printers())
    monkeypatch.setattr(status_api, "printer_status", {})
    client = status_api.app.test_client()

    response = client.get("/api/schedule?days=1")

    assert response.status_code == 200
    assert response.get_json()["horizon_days"] == 1
    assert client.get("/api/schedule?days=15").status_code == 400
    assert client.post("/api/schedule").status_code == 405
