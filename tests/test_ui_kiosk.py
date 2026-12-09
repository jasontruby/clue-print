"""Playwright E2E smoke test against the running local container on port 8080."""
import pytest

BASE_URL = "http://127.0.0.1:8080"


@pytest.mark.e2e
def test_shop_tv_1080p_renders_every_configured_printer_without_errors():
    import json
    from urllib.request import urlopen

    from playwright.sync_api import sync_playwright

    with urlopen(f"{BASE_URL}/api/status/printers", timeout=10) as status_response:
        status_body = json.load(status_response)
    configured = status_body.get("printers", status_body) if isinstance(status_body, dict) else status_body
    expected_tiles = len(configured)
    assert expected_tiles > 0

    console_errors = []

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1920, "height": 1080})
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text)
            if msg.type == "error"
            else None,
        )

        response = page.goto(BASE_URL, wait_until="networkidle")
        assert response.status == 200

        tiles = page.locator("[data-printer-card], .printer-card")
        assert tiles.count() == expected_tiles
        assert page.locator(".printer-snapshot img").count() == expected_tiles
        page.wait_for_function(
            "[...document.querySelectorAll('.printer-snapshot img')]"
            ".every(img => img.complete && img.naturalWidth === 640 && img.naturalHeight === 360)"
        )

        has_overflow = page.evaluate(
            "document.documentElement.scrollWidth > window.innerWidth"
        )
        assert has_overflow is False
        pressed = page.locator(".layout-btn[aria-pressed='true']")
        assert pressed.count() == 1
        page.locator(".layout-btn[data-layout='4']").click()
        assert page.locator(".layout-btn[data-layout='4']").get_attribute(
            "aria-pressed"
        ) == "true"
        page.locator(".layout-btn[data-layout='auto']").click()
        assert page.locator(".reset-btn").count() == 0
        assert page.request.get(
            f"{BASE_URL}/api/status/history/health"
        ).status == 200
        assert page.request.get(
            f"{BASE_URL}/api/status/history/runs?page=1&page_size=10"
        ).status == 200
        page.locator("#history-tab").click()
        assert page.locator("#history-view").is_visible()
        assert page.locator("#history-events").evaluate(
            "(events) => Boolean(events.closest('.history-table-wrap')"
            ".compareDocumentPosition(document.getElementById('history-filters'))"
            " & Node.DOCUMENT_POSITION_FOLLOWING)"
        )
        assert page.locator("#history-export-runs").evaluate(
            "(link) => Boolean(link.closest('.history-export-actions')"
            ".compareDocumentPosition(document.getElementById('history-filters'))"
            " & Node.DOCUMENT_POSITION_FOLLOWING)"
        )
        assert not page.locator("#layout-controls").is_visible()
        assert page.locator("#history-message").inner_text() != ""
        page.wait_for_function(
            "document.getElementById('history-health').dataset.health !== 'unknown'"
        )
        assert page.locator("#history-health").get_attribute("data-health") in (
            "ok",
            "warn",
        )
        # Run timelines open in a modal dialog that Escape closes.
        timeline = page.locator(".history-timeline-button")
        if timeline.count():
            timeline.first.click()
            assert page.locator("#run-dialog").is_visible()
            page.keyboard.press("Escape")
            assert not page.locator("#run-dialog").is_visible()
        page.locator("#history-query").fill("sample job")
        page.locator("#history-state").select_option("printing")
        # Export links only follow filters after Search loads matching results.
        assert page.locator("#history-pending").is_visible()
        page.locator("#history-search").click()
        page.wait_for_function(
            "document.getElementById('history-pending').hidden"
            " && !document.getElementById('history-search').disabled"
        )
        runs_export = page.locator("#history-export-runs").get_attribute("href")
        assert "kind=runs" in runs_export
        assert "q=sample+job" in runs_export
        events_export = page.locator("#history-export-events").get_attribute("href")
        assert "kind=events" in events_export
        assert "q=sample+job" in events_export
        assert "state=printing" in events_export
        runs_response = page.request.get(f"{BASE_URL}{runs_export}")
        assert runs_response.status == 200
        assert runs_response.headers["content-type"].startswith("text/csv")
        assert runs_response.body().startswith(b"\xef\xbb\xbf")
        page.locator("#schedule-tab").click()
        assert page.locator("#schedule-view").is_visible()
        page.wait_for_function(
            "document.getElementById('schedule-content').hidden === false"
        )
        assert "printer-hours available" in page.locator(
            "#schedule-weekly-total"
        ).inner_text()
        assert page.locator("#schedule-capacity tr").count() > 0
        assert not page.locator("#layout-controls").is_visible()
        page.keyboard.press("ArrowRight")
        assert page.locator("#history-view").is_visible()
        page.keyboard.press("Home")
        assert page.locator("#live-view").is_visible()
        assert console_errors == []

        assert page.goto(f"{BASE_URL}/settings.html").status in (403, 404)
        assert page.goto(f"{BASE_URL}/setup.html").status in (403, 404)

        browser.close()
