"""Deterministic plate-name matching across Drive, Asana, and Bambu."""
import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class PlateIdentity:
    game_code: str
    unit_code: str
    plate_slug: str
    canonical_key: str


def _slug(value):
    value = unicodedata.normalize("NFKC", str(value or "")).strip()
    value = re.sub(r"[\s\-/]+", "_", value)
    value = re.sub(r"[^A-Za-z0-9]+", "_", value)
    value = re.sub(r"_+", "_", value)
    return value.strip("_").upper()


def _upper_key(value):
    value = unicodedata.normalize("NFKC", str(value or "")).strip().upper()
    value = re.sub(r"[^A-Z0-9]+", "", value)
    return value


def normalize_plate_name(raw):
    if not isinstance(raw, str):
        return None
    name = unicodedata.normalize("NFKC", raw).strip()
    if not name:
        return None

    name = name.replace("\\_", "_").replace("\\-", "-")
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = name.replace("\u2013", "-").replace("\u2014", "-")
    name = re.sub(r"(?:\.(?:gcode\.3mf|3mf|gcode|stl))+$", "", name, flags=re.I)
    name = re.sub(r"\s*\[(?:[^\]]*)\]\s*$", "", name)
    name = re.sub(r"\s*\((?:[^\)]*)\)\s*$", "", name)
    name = name.strip()

    bracket_match = re.fullmatch(
        r"\[([^\]]+)\]\s*\[([^\]]+)\]\s*-\s*(.+)",
        name,
    )
    if bracket_match:
        game = _upper_key(bracket_match.group(1))
        unit = _upper_key(bracket_match.group(2))
        plate = _slug(bracket_match.group(3))
    else:
        name = re.sub(r"_\s*-\s*_", " - ", name)
        name = re.sub(r"\s*[-–—]\s*", " - ", name)
        match = re.fullmatch(r"\s*([A-Za-z0-9]+(?:\s+[A-Za-z0-9]+)?)\s+-\s+(.+)\s*", name)
        if not match:
            return None
        prefix = match.group(1).strip()
        plate = _slug(match.group(2))

        spaced_prefix = prefix.split()
        if len(spaced_prefix) == 2:
            game = _upper_key(spaced_prefix[0])
            unit = _upper_key(spaced_prefix[1])
        else:
            compact = _upper_key(prefix)
            unit_match = re.search(r"(U\d+)$", compact)
            if unit_match:
                unit = unit_match.group(1)
                game = compact[:unit_match.start()]
            else:
                unit = ""
                game = compact

    if not game or not plate or (unit and not re.fullmatch(r"U\d+", unit)):
        return None
    key = f"{game}{unit}::{plate}"
    return PlateIdentity(game, unit, plate, key)
