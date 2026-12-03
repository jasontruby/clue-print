"""Playwright E2E smoke test against the running local container on port 8080."""
import pytest

BASE_URL = "http://127.0.0.1:8080"


@pytest.mark.e2e
def test_shop_tv_1080p_renders_29_tiles_without_errors():
    from playwright.sync_api import sync_playwright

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
        assert tiles.count() == 29

        has_overflow = page.evaluate(
            "document.documentElement.scrollWidth > window.innerWidth"
        )
        assert has_overflow is False
        assert page.request.get(
            f"{BASE_URL}/api/status/history/health"
        ).status == 200
        assert page.request.get(
            f"{BASE_URL}/api/status/history/runs?page=1&page_size=10"
        ).status == 200
        page.locator("#history-tab").click()
        assert page.locator("#history-view").is_visible()
        assert page.locator("#history-message").inner_text() != ""
        assert console_errors == []

        assert page.goto(f"{BASE_URL}/settings.html").status in (403, 404)
        assert page.goto(f"{BASE_URL}/setup.html").status in (403, 404)

        browser.close()
