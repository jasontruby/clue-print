import pytest

from plate_matcher import normalize_plate_name


@pytest.mark.parametrize(
    "raw_input, expected_game, expected_unit, expected_slug, expected_key",
    [
        ("G12U1 - Gear Plate 02", "G12", "U1", "GEAR_PLATE_02", "G12U1::GEAR_PLATE_02"),
        ("G12U1 – Gear Plate 02 [Rush]", "G12", "U1", "GEAR_PLATE_02", "G12U1::GEAR_PLATE_02"),
        ("G12U1 - Gear Plate 02 (v2)", "G12", "U1", "GEAR_PLATE_02", "G12U1::GEAR_PLATE_02"),
        (r"G12U1\_-\_Gear_Plate_02.gcode.3mf", "G12", "U1", "GEAR_PLATE_02", "G12U1::GEAR_PLATE_02"),
        ("/cache/G12U1_-_Gear_Plate_02.3mf", "G12", "U1", "GEAR_PLATE_02", "G12U1::GEAR_PLATE_02"),
        (r"C:\Prints\G08U2-Latch_Housing.gcode", "G08", "U2", "LATCH_HOUSING", "G08U2::LATCH_HOUSING"),
        ("g08 u2 — latch housing.stl", "G08", "U2", "LATCH_HOUSING", "G08U2::LATCH_HOUSING"),
        ("G12 - Shared_Base_Plate.3mf", "G12", "", "SHARED_BASE_PLATE", "G12::SHARED_BASE_PLATE"),
    ],
)
def test_normalize_valid_plate_names(
    raw_input, expected_game, expected_unit, expected_slug, expected_key
):
    identity = normalize_plate_name(raw_input)
    assert identity is not None
    assert identity.game_code == expected_game
    assert identity.unit_code == expected_unit
    assert identity.plate_slug == expected_slug
    assert identity.canonical_key == expected_key


def test_cross_system_canonical_match():
    drive_id = normalize_plate_name("G12U1 - Gear Plate 02")
    asana_id = normalize_plate_name("G12U1 – Gear Plate 02 [Priority]")
    bambu_id = normalize_plate_name("/data/G12U1_-_Gear_Plate_02.gcode.3mf")

    assert drive_id is not None
    assert asana_id is not None
    assert bambu_id is not None
    assert drive_id.canonical_key == asana_id.canonical_key == bambu_id.canonical_key


@pytest.mark.parametrize(
    "invalid_input",
    [
        None,
        "",
        "   ",
        "test_cube_v2.3mf",
        "G12U1",
        "G12U1 - ",
        "G12U1 - [Rush]",
        "Random Print Job.gcode.3mf",
    ],
)
def test_normalize_invalid_plate_names_return_none(invalid_input):
    assert normalize_plate_name(invalid_input) is None
