import csv
import io
from urllib.parse import parse_qs, urlsplit

import pytest

from scripts import upload_history_to_drive as uploader


def csv_payload(kind, row):
    headers = uploader.RUN_HEADERS if kind == "runs" else uploader.EVENT_HEADERS
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(headers)
    if row is not None:
        writer.writerow(row)
    return b"\xef\xbb\xbf" + output.getvalue().encode("utf-8")


def test_export_url_encodes_only_filters_supported_for_each_export():
    filters = {
        "printer_id": "3",
        "from": "2026-12-01",
        "q": "part & tool",
        "outcome": "completed",
        "state": "printing",
        "type": "paused",
        "not_allowed": "discard this",
    }

    runs_url = uploader.build_export_url("http://127.0.0.1:8080/", "runs", filters)
    runs_query = parse_qs(urlsplit(runs_url).query)
    assert urlsplit(runs_url).path == "/api/status/history/export.csv"
    assert runs_query == {
        "kind": ["runs"],
        "printer_id": ["3"],
        "from": ["2026-12-01"],
        "q": ["part & tool"],
        "outcome": ["completed"],
    }

    events_url = uploader.build_export_url("http://127.0.0.1:8080", "events", filters)
    events_query = parse_qs(urlsplit(events_url).query)
    assert events_query["state"] == ["printing"]
    assert events_query["type"] == ["paused"]
    assert "outcome" not in events_query
    assert "not_allowed" not in events_query


def test_export_url_rejects_non_http_or_credential_bearing_urls():
    with pytest.raises(ValueError):
        uploader.build_export_url("file:///tmp", "runs", {})
    with pytest.raises(ValueError):
        uploader.build_export_url("https://user:secret@example.com", "runs", {})


def test_csv_validation_requires_expected_columns_safe_cells_and_numeric_values():
    safe_row = [
        "2026-12-01T10:00:00+00:00", "", "Printer", "1",
        "P1S", "'=SUM(1,1)", "in_progress", "12.5",
    ]
    assert uploader.validate_csv_export(
        csv_payload("runs", safe_row), "runs"
    ) == 1

    unsafe_row = list(safe_row)
    unsafe_row[5] = "=HYPERLINK(\"https://example.invalid\")"
    with pytest.raises(ValueError, match="unsafe spreadsheet cell"):
        uploader.validate_csv_export(csv_payload("runs", unsafe_row), "runs")

    invalid_number = list(safe_row)
    invalid_number[7] = "NaN"
    with pytest.raises(ValueError, match="non-finite"):
        uploader.validate_csv_export(csv_payload("runs", invalid_number), "runs")

    with pytest.raises(ValueError, match="unexpected column layout"):
        uploader.validate_csv_export(b"\xef\xbb\xbfnot,a,history,export\r\n", "runs")

    event_row = [
        "2026-12-01T10:00:00+00:00", "Printer", "1",
        "P1S", "state_changed", "printing", "sample.3mf", "12.5",
    ]
    assert uploader.validate_csv_export(
        csv_payload("events", event_row), "events"
    ) == 1
    event_row[2] = "printer-one"
    with pytest.raises(ValueError, match="non-numeric"):
        uploader.validate_csv_export(csv_payload("events", event_row), "events")


def test_drive_upload_creates_only_csv_file_in_preconfigured_folder():
    payload = csv_payload(
        "runs",
        ["2026-12-01T10:00:00+00:00", "", "Printer", "1",
         "P1S", "sample.3mf", "completed", "100"],
    )
    captured = {}

    class FakeMedia:
        def __init__(self, stream, mimetype, resumable):
            captured["media"] = stream.read()
            captured["mimetype"] = mimetype
            captured["resumable"] = resumable

    class FakeRequest:
        def __init__(self, result):
            self.result = result

        def execute(self):
            return self.result

    drive_file = {}
    class FakeFiles:
        def get(self, **kwargs):
            return FakeRequest({
                "id": kwargs["fileId"],
                "mimeType": "application/vnd.google-apps.folder",
                "driveId": "shared-drive-id",
                "trashed": False,
            })

        def list(self, **kwargs):
            captured["query"] = kwargs
            files = [drive_file.copy()] if drive_file else []
            return FakeRequest({"files": files})

        def create(self, **kwargs):
            captured.update(kwargs)
            drive_file.update({
                "id": "drive-file-id",
                "name": kwargs["body"]["name"],
                "appProperties": kwargs["body"]["appProperties"],
            })
            captured["create_count"] = captured.get("create_count", 0) + 1
            return FakeRequest({"id": drive_file["id"], "name": drive_file["name"]})

        def update(self, **kwargs):
            captured["update"] = kwargs
            drive_file.update({
                "name": kwargs["body"]["name"],
                "appProperties": kwargs["body"]["appProperties"],
            })
            captured["updated_media"] = captured["media"]
            return FakeRequest({"id": drive_file["id"], "name": drive_file["name"]})

    class FakeDrive:
        def files(self):
            return FakeFiles()

    filters = {"printer_id": "1"}
    api_url = "http://127.0.0.1:8080"
    filename, rows, action = uploader.upload_csv_to_drive(
        FakeDrive(),
        FakeMedia,
        "shared-folder-id",
        "runs",
        payload,
        api_url,
        filters,
    )

    assert filename.startswith("printer-history-runs-")
    assert filename.endswith(".csv")
    assert rows == 1
    assert action == "Created"
    assert captured["body"] == {
        "name": filename,
        "mimeType": "text/csv",
        "parents": ["shared-folder-id"],
        "appProperties": drive_file["appProperties"],
    }
    assert captured["supportsAllDrives"] is True
    assert captured["fields"] == "id,name"
    assert captured["media"] == payload
    assert captured["mimetype"] == "text/csv"
    assert captured["resumable"] is True
    assert captured["query"]["corpora"] == "drive"
    assert captured["query"]["driveId"] == "shared-drive-id"
    assert drive_file["appProperties"]["historyExportSha256"]

    duplicate_name, duplicate_rows, duplicate_action = uploader.upload_csv_to_drive(
        FakeDrive(),
        FakeMedia,
        "shared-folder-id",
        "runs",
        payload,
        api_url,
        filters,
    )
    assert duplicate_name == filename
    assert duplicate_rows == 1
    assert duplicate_action == "Already up to date"
    assert captured["create_count"] == 1
    assert "update" not in captured

    changed_payload = csv_payload(
        "runs",
        ["2026-12-01T10:00:00+00:00", "", "Printer", "1",
         "P1S", "new-sample.3mf", "completed", "100"],
    )
    updated_name, updated_rows, updated_action = uploader.upload_csv_to_drive(
        FakeDrive(),
        FakeMedia,
        "shared-folder-id",
        "runs",
        changed_payload,
        api_url,
        filters,
    )
    assert updated_name == filename
    assert updated_rows == 1
    assert updated_action == "Updated"
    assert captured["create_count"] == 1
    assert captured["updated_media"] == changed_payload


@pytest.mark.parametrize(
    ("search_result", "message"),
    [
        ({"files": [{"id": "one"}, {"id": "two"}]}, "duplicate files"),
        ({"files": [], "incompleteSearch": True}, "confirm whether"),
    ],
)
def test_drive_upload_refuses_uncertain_duplicate_search(search_result, message):
    class FakeRequest:
        def __init__(self, result):
            self.result = result

        def execute(self):
            return self.result

    class FakeFiles:
        def get(self, **kwargs):
            return FakeRequest({
                "id": kwargs["fileId"],
                "mimeType": "application/vnd.google-apps.folder",
                "driveId": "shared-drive-id",
                "trashed": False,
            })

        def list(self, **kwargs):
            return FakeRequest(search_result)

        def create(self, **kwargs):
            pytest.fail("Ambiguous duplicate exports must not create another file")

    class FakeDrive:
        def files(self):
            return FakeFiles()

    payload = csv_payload("runs", None)
    with pytest.raises(RuntimeError, match=message):
        uploader.upload_csv_to_drive(
            FakeDrive(),
            lambda *args, **kwargs: None,
            "shared-folder-id",
            "runs",
            payload,
            "http://127.0.0.1:8080",
            {},
        )
