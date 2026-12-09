from app.sheet_sync import parse_sheet_status


def test_sheet_status_parser_updates_down_by_name_or_id():
    values = [
        ["Printer ID", "Printer Name", "Status", "Model"],
        ["1", "Bedslam", "Down", "P1S"],
        ["2", "PLAdriver", "Active", "P1S"],
    ]
    result = parse_sheet_status(values)

    assert result["1"]["is_down"] is True
    assert result["bedslam"]["is_down"] is True
    assert result["2"]["is_down"] is False
