#!/usr/bin/env python3
"""Enforce SEC-01: allow ONLY the single approved P1S pushall .publish() call."""
import ast
import sys
from pathlib import Path

ALLOWED_FILE = Path("app/mqtt_pushall.py")
APPROVED_MARKER = "# APPROVED:P1S_PUSHALL"
VIOLATIONS = []
APPROVED_COUNT = 0

for path in Path(".").rglob("*.py"):
    if any(part in {".git", "venv", ".venv", "__pycache__"} for part in path.parts):
        continue
    if path.name == "check_readonly_mqtt.py":
        continue

    source = path.read_text(encoding="utf-8", errors="ignore")
    tree = ast.parse(source, filename=str(path))
    lines = source.splitlines()

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "publish":
                prev_line = lines[node.lineno - 2] if node.lineno >= 2 else ""
                curr_line = lines[node.lineno - 1] if node.lineno <= len(lines) else ""
                is_allowed_file = path.as_posix().endswith(ALLOWED_FILE.as_posix())
                has_marker = APPROVED_MARKER in prev_line or APPROVED_MARKER in curr_line

                if is_allowed_file and has_marker:
                    APPROVED_COUNT += 1
                    continue

                VIOLATIONS.append(f"{path}:{node.lineno}: {curr_line.strip()}")

if VIOLATIONS:
    print("FAIL (SEC-01): Unapproved MQTT .publish() call(s) detected:")
    for v in VIOLATIONS:
        print(f"  - {v}")
    sys.exit(1)

if APPROVED_COUNT > 1:
    print(
        f"FAIL (SEC-01): Expected at most 1 approved pushall call, found {APPROVED_COUNT}."
    )
    sys.exit(1)

print(
    f"PASS (SEC-01): {APPROVED_COUNT} approved P1S pushall call(s), 0 unauthorized publishes."
)
