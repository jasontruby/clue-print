"""29-printer synthetic farm fixture matching EPD fleet counts (dummy secrets only)."""
import pytest

FLEET_SPEC = [
    ("P1S", "192.168.6", 10, 2),  # 10 P1S (2 down)
    ("X1E", "192.168.2", 8, 1),   # 8 X1E (1 down)
    ("H2D", "192.168.1", 2, 0),   # 2 H2D (0 down)
    ("H2C", "192.168.2", 3, 1),   # 3 H2C (1 down)
    ("X2D", "192.168.1", 6, 1),   # 6 X2D (1 down)
]


@pytest.fixture
def mock_29_printers():
    printers = []
    idx = 1
    for model, subnet, count, down_count in FLEET_SPEC:
        for i in range(count):
            is_down = i < down_count
            printers.append({
                "id": f"printer-{idx:02d}",
                "name": f"Mock-{model}-{i + 1:02d}",
                "model": model,
                "ip": f"{subnet}.{100 + idx}",
                "serial": f"DUMMY_SER_{idx:06d}",
                "access_code": f"DUMMY{idx:03d}",
                "online": not is_down,
                "state": "offline" if is_down else ("printing" if idx % 2 == 0 else "idle"),
                "progress_pct": 0 if is_down else (50 if idx % 2 == 0 else 0),
            })
            idx += 1
    return printers
