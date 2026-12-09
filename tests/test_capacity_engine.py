from datetime import date, datetime, timedelta, timezone
import pytest

from capacity_engine import CapacityEngine, FarmScheduleConfig, PlateTask


EST = timezone(timedelta(hours=-5))


@pytest.fixture
def engine():
    return CapacityEngine(FarmScheduleConfig())


def test_before_opening_snaps_to_930_same_day(engine):
    early = datetime(2026, 12, 7, 6, 15, tzinfo=EST)
    assert engine.next_valid_start(early) == datetime(2026, 12, 7, 9, 30, tzinfo=EST)


def test_monday_6pm_cutoff_snaps_to_tuesday(engine):
    valid = datetime(2026, 12, 7, 17, 50, tzinfo=EST)
    late = datetime(2026, 12, 7, 18, 5, tzinfo=EST)
    assert engine.next_valid_start(valid) == valid
    assert engine.next_valid_start(late) == datetime(2026, 12, 8, 9, 30, tzinfo=EST)


def test_tue_to_fri_8pm_cutoff(engine):
    valid = datetime(2026, 12, 8, 19, 45, tzinfo=EST)
    late = datetime(2026, 12, 8, 20, 5, tzinfo=EST)
    assert engine.next_valid_start(valid) == valid
    assert engine.next_valid_start(late) == datetime(2026, 12, 9, 9, 30, tzinfo=EST)


def test_weekend_toggle_skips_to_monday():
    config = FarmScheduleConfig()
    config.windows[5] = None
    config.windows[6] = None
    engine = CapacityEngine(config)
    assert engine.next_valid_start(datetime(2026, 12, 11, 20, 15, tzinfo=EST)) == datetime(
        2026, 12, 14, 9, 30, tzinfo=EST
    )


def test_overnight_plate_snaps_next_plate_to_morning(engine):
    now = datetime(2026, 12, 8, 19, 45, tzinfo=EST)
    tasks = [
        PlateTask("gid-1", "G12U1 - Overnight_Plate", "G12", 10.0, "x1c-01", date(2026, 12, 10)),
        PlateTask("gid-2", "G12U1 - Morning_Plate", "G12", 4.0, "x1c-01", date(2026, 12, 10)),
    ]
    schedules = engine.simulate_assigned_queues(now, ["x1c-01"], {}, tasks)
    first, second = schedules["x1c-01"]
    assert first.start_at == now
    assert first.end_at == datetime(2026, 12, 9, 5, 45, tzinfo=EST)
    assert second.start_at == datetime(2026, 12, 9, 9, 30, tzinfo=EST)
    assert second.end_at == datetime(2026, 12, 9, 13, 30, tzinfo=EST)


def test_queue_sorts_by_gate_date_and_reuses_generator_for_each_printer(engine):
    now = datetime(2026, 12, 7, 9, 30, tzinfo=EST)
    tasks = (
        task for task in [
            PlateTask("later", "Later plate", "G12", 1.0, "x1c-01", date(2026, 12, 9)),
            PlateTask("earlier", "Earlier plate", "G12", 1.0, "x1c-01", date(2026, 12, 8)),
            PlateTask("other", "Other printer", "G12", 1.0, "x1c-02", date(2026, 12, 8)),
        ]
    )
    schedules = engine.simulate_assigned_queues(
        now, ["x1c-01", "x1c-02"], {}, tasks
    )

    assert [item.gid for item in schedules["x1c-01"]] == ["earlier", "later"]
    assert [item.gid for item in schedules["x1c-02"]] == ["other"]


def test_long_overnight_plate_applies_changeover(engine):
    now = datetime(2026, 12, 8, 19, 45, tzinfo=EST)
    tasks = [
        PlateTask("gid-1", "G12U1 - Long_Plate", "G12", 15.0, "x1c-01", date(2026, 12, 10)),
        PlateTask("gid-2", "G12U1 - Followup_Plate", "G12", 2.0, "x1c-01", date(2026, 12, 10)),
    ]
    schedules = engine.simulate_assigned_queues(now, ["x1c-01"], {}, tasks)
    first, second = schedules["x1c-01"]
    assert first.end_at == datetime(2026, 12, 9, 10, 45, tzinfo=EST)
    assert second.start_at == datetime(2026, 12, 9, 10, 55, tzinfo=EST)


def test_live_mqtt_remaining_offsets_first_plate(engine):
    now = datetime(2026, 12, 8, 10, 0, tzinfo=EST)
    mqtt_state = {"x1c-01": {"status": "running", "remaining_minutes": 50}}
    tasks = [PlateTask("gid-1", "G12U1 - Next_Plate", "G12", 3.0, "x1c-01", date(2026, 12, 10))]
    schedules = engine.simulate_assigned_queues(now, ["x1c-01"], mqtt_state, tasks)
    assert schedules["x1c-01"][0].start_at == datetime(2026, 12, 8, 11, 0, tzinfo=EST)


def test_daily_capacity_monday_vs_tuesday(engine):
    now = datetime(2026, 12, 7, 9, 30, tzinfo=EST)
    tasks = [PlateTask("gid-1", "G12U1 - Plate_A", "G12", 6.5, "x1c-01", date(2026, 12, 10))]
    schedules = engine.simulate_assigned_queues(now, ["x1c-01", "x1c-02"], {}, tasks)
    daily = engine.compute_daily_capacity(date(2026, 12, 7), 2, 2, schedules)
    assert daily[0].available_hours == 33.0
    assert daily[0].scheduled_hours == 6.5
    assert daily[0].remaining_hours == 26.5
    assert daily[1].available_hours == 37.0


def test_gate_risk_green(engine):
    now = datetime(2026, 12, 7, 9, 30, tzinfo=EST)
    tasks = [
        PlateTask("gid-1", "G12U1 - Plate_1", "G12", 6.0, "x1c-01", date(2026, 12, 8)),
        PlateTask("gid-2", "G12U1 - Plate_2", "G12", 6.0, None, date(2026, 12, 8)),
    ]
    schedules = engine.simulate_assigned_queues(now, ["x1c-01", "x1c-02"], {}, tasks)
    risks = engine.evaluate_gate_risk(now, 2, tasks, schedules)
    assert len(risks) == 1
    assert risks[0].status == "GREEN"
    assert risks[0].unassigned_hours == 6.0
    assert risks[0].capacity_buffer_hours > 0


def test_gate_risk_red_single_printer_bottleneck(engine):
    now = datetime(2026, 12, 7, 9, 30, tzinfo=EST)
    gate = date(2026, 12, 7)
    tasks = [PlateTask("gid-1", "G12U1 - Heavy_1", "G12", 18.0, "x1c-01", gate)]
    printers = [f"x1c-{i:02d}" for i in range(1, 11)]
    schedules = engine.simulate_assigned_queues(now, printers, {}, tasks)
    risks = engine.evaluate_gate_risk(now, 10, tasks, schedules)
    assert risks[0].status == "RED"
    assert risks[0].late_plate_count == 1
    assert risks[0].capacity_buffer_hours > 0


def test_gate_risk_red_unassigned_deficit(engine):
    now = datetime(2026, 12, 7, 9, 30, tzinfo=EST)
    gate = date(2026, 12, 7)
    tasks = [
        PlateTask("gid-1", "G12U1 - Backlog_1", "G12", 12.5, None, gate),
        PlateTask("gid-2", "G12U1 - Backlog_2", "G12", 12.5, None, gate),
    ]
    schedules = engine.simulate_assigned_queues(now, ["x1c-01"], {}, tasks)
    risks = engine.evaluate_gate_risk(now, 1, tasks, schedules)
    assert risks[0].status == "RED"
    assert risks[0].late_plate_count == 0
    assert risks[0].capacity_buffer_hours == -8.5


def test_gate_buffer_includes_assigned_and_unassigned_demand(engine):
    now = datetime(2026, 12, 7, 9, 30, tzinfo=EST)
    gate = date(2026, 12, 7)
    tasks = [
        PlateTask("assigned", "Assigned", "G12", 10.0, "x1c-01", gate),
        PlateTask("unassigned", "Unassigned", "G12", 8.0, None, gate),
    ]
    schedules = engine.simulate_assigned_queues(now, ["x1c-01"], {}, tasks)

    risk = engine.evaluate_gate_risk(now, 1, tasks, schedules)[0]

    assert risk.status == "RED"
    assert risk.unassigned_hours == 8.0
    assert risk.capacity_buffer_hours == -1.5


def test_later_gate_buffer_includes_earlier_due_work(engine):
    now = datetime(2026, 12, 7, 9, 30, tzinfo=EST)
    tasks = [
        PlateTask("first", "First", "G12", 18.0, None, date(2026, 12, 7)),
        PlateTask("second", "Second", "G12", 18.0, None, date(2026, 12, 8)),
    ]
    schedules = engine.simulate_assigned_queues(now, ["x1c-01"], {}, tasks)

    risks = engine.evaluate_gate_risk(now, 1, tasks, schedules)

    assert risks[1].capacity_buffer_hours == -1.0
    assert risks[1].unassigned_hours == 36.0
