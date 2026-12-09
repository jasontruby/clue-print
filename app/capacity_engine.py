"""Farm staffing, overnight spillover, capacity, and gate-risk calculations."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Dict, Iterable, List, Optional


@dataclass(frozen=True)
class StaffedWindow:
    open_at: time
    close_at: time


@dataclass
class PlateTask:
    gid: str
    name: str
    game_code: str
    est_hours: float
    printer_id: Optional[str]
    gate_due_on: Optional[date]


@dataclass(frozen=True)
class ScheduledPlate:
    gid: str
    name: str
    printer_id: str
    start_at: datetime
    end_at: datetime
    gate_due_on: Optional[date]


@dataclass(frozen=True)
class DailyCapacity:
    day: date
    available_hours: float
    scheduled_hours: float
    remaining_hours: float


@dataclass(frozen=True)
class GateRisk:
    gate_due_on: date
    status: str
    unassigned_hours: float
    capacity_buffer_hours: float
    late_plate_count: int


class FarmScheduleConfig:
    def __init__(self):
        # Weekday indexes follow Python: Monday=0 through Sunday=6.
        monday = StaffedWindow(time(9, 30), time(18, 0))
        weekday = StaffedWindow(time(9, 30), time(20, 0))
        weekend = StaffedWindow(time(9, 30), time(18, 0))
        self.windows: Dict[int, Optional[StaffedWindow]] = {
            0: monday,
            1: weekday,
            2: weekday,
            3: weekday,
            4: weekday,
            5: weekend,
            6: weekend,
        }
        self.changeover_minutes = 10
        self.expected_overnight_hours = 8.0


class CapacityEngine:
    def __init__(self, config: Optional[FarmScheduleConfig] = None):
        self.config = config or FarmScheduleConfig()

    def next_valid_start(self, candidate: datetime) -> datetime:
        current = candidate
        for _ in range(14):
            window = self.config.windows.get(current.weekday())
            if window is not None:
                open_dt = datetime.combine(current.date(), window.open_at, tzinfo=current.tzinfo)
                close_dt = datetime.combine(current.date(), window.close_at, tzinfo=current.tzinfo)
                if current <= close_dt:
                    if current < open_dt:
                        return open_dt
                    return current
            current = datetime.combine(
                current.date() + timedelta(days=1),
                time(0, 0),
                tzinfo=current.tzinfo,
            )
            window = self.config.windows.get(current.weekday())
            if window is not None:
                return datetime.combine(current.date(), window.open_at, tzinfo=current.tzinfo)
        raise RuntimeError("No staffed start window is configured")

    def simulate_assigned_queues(
        self,
        now: datetime,
        printer_ids: Iterable[str],
        mqtt_state: Dict,
        tasks: Iterable[PlateTask],
    ) -> Dict[str, List[ScheduledPlate]]:
        printer_ids = list(printer_ids)
        tasks = list(tasks)
        schedules = {printer_id: [] for printer_id in printer_ids}
        changeover = timedelta(minutes=self.config.changeover_minutes)

        for printer_id in printer_ids:
            assigned = sorted(
                (task for task in tasks if task.printer_id == printer_id),
                key=lambda task: task.gate_due_on or date.max,
            )
            previous_end = None
            live = mqtt_state.get(printer_id, {})
            for index, task in enumerate(assigned):
                if index == 0:
                    candidate = now
                    if str(live.get("status", "")).lower() in ("running", "printing", "pause", "paused"):
                        remaining = live.get("remaining_minutes")
                        if remaining is not None:
                            try:
                                candidate = now + timedelta(minutes=max(0, int(remaining))) + changeover
                            except (TypeError, ValueError):
                                pass
                    start = self.next_valid_start(candidate)
                else:
                    start = self.next_valid_start(previous_end + changeover)
                end = start + timedelta(hours=max(0.0, float(task.est_hours)))
                scheduled = ScheduledPlate(
                    gid=task.gid,
                    name=task.name,
                    printer_id=printer_id,
                    start_at=start,
                    end_at=end,
                    gate_due_on=task.gate_due_on,
                )
                schedules[printer_id].append(scheduled)
                previous_end = end
        return schedules

    def compute_daily_capacity(
        self,
        day: date,
        horizon_days: int,
        active_printer_count: int,
        schedules: Dict[str, List[ScheduledPlate]],
    ) -> List[DailyCapacity]:
        result = []
        for offset in range(max(0, horizon_days)):
            current_day = day + timedelta(days=offset)
            staffed_hours = self._staffed_hours(current_day)
            if staffed_hours <= 0:
                available = 0.0
            else:
                available = min(
                    24.0,
                    staffed_hours + self.config.expected_overnight_hours,
                ) * max(0, active_printer_count)
            scheduled = 0.0
            for printer_tasks in schedules.values():
                for task in printer_tasks:
                    overlap_start = datetime.combine(current_day, time(0, 0), tzinfo=task.start_at.tzinfo)
                    overlap_end = overlap_start + timedelta(days=1)
                    overlap = max(
                        timedelta(0),
                        min(task.end_at, overlap_end) - max(task.start_at, overlap_start),
                    )
                    scheduled += overlap.total_seconds() / 3600.0
            result.append(DailyCapacity(
                current_day,
                available,
                scheduled,
                available - scheduled,
            ))
        return result

    def evaluate_gate_risk(
        self,
        now: datetime,
        active_printer_count: int,
        tasks: Iterable[PlateTask],
        schedules: Dict[str, List[ScheduledPlate]],
    ) -> List[GateRisk]:
        tasks = list(tasks)
        gates = sorted({task.gate_due_on for task in tasks if task.gate_due_on is not None})
        result = []
        for gate in gates:
            gate_tasks = [
                task for task in tasks
                if task.gate_due_on is not None and task.gate_due_on <= gate
            ]
            demand = sum(
                float(task.est_hours)
                for task in gate_tasks
            )
            late_ids = set()
            for task in gate_tasks:
                if task.printer_id is None:
                    continue
                gate_deadline = datetime.combine(
                    task.gate_due_on,
                    time(23, 59, 59),
                    tzinfo=now.tzinfo,
                )
                scheduled = [
                    item
                    for printer_tasks in schedules.values()
                    for item in printer_tasks
                    if item.gid == task.gid
                ]
                if scheduled and scheduled[0].end_at > gate_deadline:
                    late_ids.add(task.gid)

            capacity = self._capacity_through_gate(now, gate, active_printer_count)
            buffer = capacity - demand
            status = "RED" if late_ids or buffer < 0 else "GREEN"
            unassigned = sum(
                float(task.est_hours)
                for task in gate_tasks
                if task.printer_id is None
            )
            result.append(GateRisk(
                gate_due_on=gate,
                status=status,
                unassigned_hours=unassigned,
                capacity_buffer_hours=buffer,
                late_plate_count=len(late_ids),
            ))
        return result

    def _staffed_hours(self, day: date) -> float:
        window = self.config.windows.get(day.weekday())
        if window is None:
            return 0.0
        return (datetime.combine(day, window.close_at) - datetime.combine(day, window.open_at)).total_seconds() / 3600.0

    def _capacity_through_gate(
        self,
        now: datetime,
        gate: date,
        active_printer_count: int,
    ) -> float:
        total = 0.0
        current = now.date()
        while current <= gate:
            window = self.config.windows.get(current.weekday())
            if window is not None:
                if current == now.date():
                    open_dt = datetime.combine(current, window.open_at, tzinfo=now.tzinfo)
                    close_dt = datetime.combine(current, window.close_at, tzinfo=now.tzinfo)
                    remaining_staffed = max(
                        timedelta(0),
                        close_dt - max(now, open_dt),
                    ).total_seconds() / 3600.0
                    day_hours = min(
                        24.0,
                        remaining_staffed + self.config.expected_overnight_hours,
                    )
                else:
                    staffed = self._staffed_hours(current)
                    day_hours = min(
                        24.0,
                        staffed + self.config.expected_overnight_hours,
                    )
                total += day_hours * max(0, active_printer_count)
            current += timedelta(days=1)
        return total
