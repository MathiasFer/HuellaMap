"""HM-61 browser end-to-end test of the Map section.

The production build runs in Chromium (Vite preview on a dynamic port) with the real React UI and
the real Leaflet map. By default ``/api/map`` is answered by an in-test fake shaped like the Map
service contract. Set ``MAP_SERVICE_URL`` (for example http://127.0.0.1:8486) to run the read-only
checks against a real Map service instead; it must already hold active reports around Quito.

Usage (after ``npm run build`` in ``frontend``):
    python tests/e2e/test_map_browser.py
"""
import json
import os
import re
import urllib.parse
import urllib.request

from playwright.sync_api import expect, sync_playwright

from test_search_browser import start_preview, stop

MAP_SERVICE_URL = os.environ.get("MAP_SERVICE_URL", "").rstrip("/")
SCREENSHOTS = os.environ.get("MAP_SCREENSHOTS", "")
SINGLE = "11111111-1111-4111-8111-111111111111"
STACKED = ["22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333"]


def pin(report_id, locality):
    return {"id": report_id, "type": "LOST", "species": "DOG", "locality": locality, "publishedAt": "2026-12-10T15:00:00Z"}


class FakeMap:
    """One report, one place with two reports and one cluster that separates from zoom 14 on."""

    def __init__(self):
        self.requests = []
        self.stacked = list(STACKED)
        self.status = 200

    def reports(self, params):
        if params.get("species") == ["CAT"]:
            return {"total": 0, "groups": []}
        groups = [
            {"latitude": -0.181, "longitude": -78.468, "count": 1, "reports": [pin(SINGLE, "La Mariscal")]},
            {"latitude": -0.2, "longitude": -78.5, "count": len(self.stacked), "reports": [pin(i, "Centro") for i in self.stacked]},
        ]
        if int(params["zoom"][0]) < 14:
            groups.append({"latitude": -0.165, "longitude": -78.44, "count": 12, "reports": [],
                           "bounds": {"west": -78.445, "south": -0.17, "east": -78.435, "north": -0.16}})
        return {"basis": "ACTIVE_REPORTS", "approximateLocations": True, "total": sum(g["count"] for g in groups), "groups": groups}

    @staticmethod
    def density(_params):
        def cell(west, count):
            return {"bounds": {"west": west, "south": -0.19, "east": west + 0.011, "north": -0.179}, "count": count}
        return {"basis": "ACTIVE_REPORTS", "minimumReports": 5, "withheld": True, "cellMeters": 1222,
                "cells": [cell(-78.48, 6), cell(-78.469, 30)],
                "topAreas": [{"locality": "La Mariscal", **cell(-78.469, 30)}]}

    def answer(self, route):
        url = urllib.parse.urlparse(route.request.url)
        assert "authorization" not in route.request.headers, "map request carried a bearer token"
        params = urllib.parse.parse_qs(url.query)
        if self.status != 200:
            route.fulfill(status=self.status, content_type="application/json", body="{}")
            return
        if MAP_SERVICE_URL:
            with urllib.request.urlopen(f"{MAP_SERVICE_URL}{url.path}?{url.query}", timeout=10) as response:
                body = response.read().decode()
        else:
            body = json.dumps(self.reports(params) if url.path.endswith("/reports") else self.density(params))
        self.requests.append((url.path, params))
        route.fulfill(status=200, content_type="application/json", body=body)


def screenshot(page, name):
    if SCREENSHOTS:
        page.screenshot(path=os.path.join(SCREENSHOTS, f"{name}.png"), full_page=True)


def new_page(browser, fake, **options):
    context = browser.new_context(locale="es-EC", **options)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    # Map tiles are external; block them so the test is hermetic.
    page.route(re.compile(r"https://tile\.openstreetmap\.org/.*"), lambda route: route.abort())
    page.route(re.compile(r".*/api/map/.*"), fake.answer)
    page.route(re.compile(r".*/api/reports/[0-9a-f-]{36}$"), lambda route: route.fulfill(status=404, body="{}"))
    return context, page, errors


def common_checks(page, frontend, fake):
    """Valid against the fake and against a real service."""
    page.goto(frontend + "/")
    page.get_by_role("link", name="Mapa", exact=True).click()
    expect(page.get_by_role("heading", name="Mapa", exact=True)).to_be_visible()
    expect(page.get_by_role("status").filter(has_text="en la zona visible")).to_have_text(re.compile(r"[1-9]\d* reportes? activos? en la zona visible"))
    expect(page.locator(".map-group, .search-map-marker").first).to_be_visible()
    expect(page.locator(".map-areas li").first).to_be_visible()
    screenshot(page, "markers")
    print("PASS public Map section from the navigation")

    page.get_by_role("button", name="Mapa de calor").click()
    expect(page.locator(".leaflet-overlay-pane path").first).to_be_visible()
    expect(page.locator(".map-group, .search-map-marker")).to_have_count(0)
    expect(page.get_by_text("5 a 9", exact=True)).to_be_visible()
    screenshot(page, "heat")
    page.reload()
    expect(page.locator(".leaflet-overlay-pane path").first).to_be_visible()
    print("PASS heatmap, legend and shareable URL")

    page.get_by_role("button", name="Reportes", exact=True).click()
    page.get_by_role("checkbox", name="Perdido").check()
    page.get_by_label("Desde").fill("2026-12-01")
    expect(page).to_have_url(re.compile(r"type=LOST.*from=2026-12-01"))
    expect(page.get_by_role("status").filter(has_text="en la zona visible")).to_be_visible()
    path, params = fake.requests[-1]
    assert params["type"] == ["LOST"] and params["publishedFrom"] == ["2026-12-01"], params
    page.get_by_role("button", name="Quitar filtros").click()
    expect(page).not_to_have_url(re.compile("type=LOST"))
    print("PASS filters of active reports by publication period")


def fake_checks(page, frontend, fake):
    page.goto(frontend + "/map?lat=-0.181&lng=-78.468&zoom=12")
    cluster = page.get_by_role("button", name="12 reportes activos. Acercar")
    expect(cluster).to_have_text("12")
    cluster.focus()
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(r"zoom=1[4-9]"))
    expect(cluster).to_have_count(0)
    print("PASS cluster opened with the keyboard")

    page.goto(frontend + "/map?lat=-0.181&lng=-78.468&zoom=13")
    place = page.locator(".map-group-place")
    place.click()
    expect(page.get_by_role("heading", name="Reportes en este lugar")).to_be_visible()
    expect(page.locator(".map-reports li")).to_have_count(2)
    # One of them is closed: the next periodic refresh removes it without any action.
    place.focus()
    fake.stacked.pop()
    expect(page.locator(".map-reports li")).to_have_count(1, timeout=20_000)
    expect(page.get_by_role("heading", name="Reportes en este lugar")).to_be_visible()
    print("PASS place with several reports and automatic refresh")

    page.locator(".search-map-marker-lost").first.click()
    expect(page).to_have_url(re.compile(r"/reports/" + SINGLE))
    page.get_by_role("link", name="← Volver al mapa").click()
    expect(page).to_have_url(re.compile(r"/map\?.*zoom=13"))
    print("PASS link to the existing report and way back to the same view")

    page.get_by_role("checkbox", name="Gato").check()
    expect(page.get_by_text("No hay reportes activos en esta zona con esos filtros.")).to_be_visible()
    fake.status = 503
    page.get_by_role("checkbox", name="Gato").uncheck()
    expect(page.get_by_role("alert")).to_contain_text("Mostramos los últimos datos recibidos")
    fake.status = 200
    page.get_by_role("button", name="Reintentar").click()
    expect(page.get_by_role("alert")).to_have_count(0)
    print("PASS empty area, failed update and recovery")


def run():
    process, frontend = start_preview()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            fake = FakeMap()
            context, page, errors = new_page(browser, fake, viewport={"width": 1280, "height": 900})
            common_checks(page, frontend, fake)
            if not MAP_SERVICE_URL:
                fake_checks(page, frontend, fake)
            assert not errors, errors
            context.close()

            context, page, errors = new_page(browser, FakeMap(), viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True)
            page.goto(frontend + "/map")
            expect(page.locator(".map-group, .search-map-marker").first).to_be_visible()
            overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert overflow <= 0, f"the phone layout overflows by {overflow}px"
            screenshot(page, "phone")
            assert not errors, errors
            print("PASS phone layout")
            browser.close()
    finally:
        stop(process)


if __name__ == "__main__":
    run()
