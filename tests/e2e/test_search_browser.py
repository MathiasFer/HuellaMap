"""HM-50 browser end-to-end test of the Search frontend, against a MOCKED backend.

The production build runs in Chromium (Vite preview on a dynamic port) with the real React UI and
the real Leaflet map. ``/api/search/reports`` and the report detail are answered by an in-test fake
that applies the contract's filters to the synthetic seed in ``fixtures/search-seed.json``.

This is not a real-backend integration test: Search Service behaviour itself is covered by its own
Testcontainers integration tests, and QA integration requires the services to be deployed there.

Usage (after ``npm run build`` in ``frontend``):
    python tests/e2e/test_search_browser.py
"""
import json
import math
import os
import re
import socket
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = ROOT / "frontend"
SEED = json.loads((Path(__file__).parent / "fixtures" / "search-seed.json").read_text(encoding="utf-8"))
CENTER = SEED["center"]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def start_preview():
    port = free_port()
    env = dict(os.environ)
    vite = FRONTEND_DIR / "node_modules" / "vite" / "bin" / "vite.js"
    process = subprocess.Popen(
        ["node", str(vite), "preview", "--host", "127.0.0.1", "--port", str(port), "--strictPort"],
        cwd=FRONTEND_DIR, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 60
    while time.time() < deadline:
        if process.poll() is not None:
            error = process.communicate()[1].strip()
            raise RuntimeError(f"Vite preview exited with status {process.returncode}: {error}")
        try:
            with urllib.request.urlopen(url + "/", timeout=2) as response:
                if response.status == 200:
                    return process, url
        except OSError:
            time.sleep(0.5)
    stop(process)
    raise RuntimeError("vite preview did not start")


def stop(process):
    """Stop the directly launched Vite process and close its output pipe."""
    if process.poll() is None:
        process.terminate()
    try:
        process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate(timeout=10)



def distance_m(a_lat, a_lng, b_lat, b_lng):
    rad = math.radians
    d_lat, d_lng = rad(b_lat - a_lat), rad(b_lng - a_lng)
    h = math.sin(d_lat / 2) ** 2 + math.cos(rad(a_lat)) * math.cos(rad(b_lat)) * math.sin(d_lng / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def fake_search(query, requests):
    """Contract-shaped fake of GET /api/search/reports over the seed reports."""
    params = urllib.parse.parse_qs(query, keep_blank_values=False)
    requests.append(params)
    items = [dict(item) for item in SEED["reports"]]
    text = params.get("q", [""])[0].lower()
    if text:
        items = [i for i in items if text in " ".join([i["description"], i.get("breed") or "", " ".join(i["colors"]), i.get("locality") or ""]).lower()]
    for key, field in (("type", "type"), ("species", "species"), ("sex", "sex")):
        if key in params:
            items = [i for i in items if i[field] in params[key]]
    if "locality" in params:
        items = [i for i in items if (i.get("locality") or "").lower() == params["locality"][0].lower()]
    if "nearLatitude" in params:
        lat, lng = float(params["nearLatitude"][0]), float(params["nearLongitude"][0])
        radius = float(params.get("radiusMeters", ["5000"])[0])
        located = []
        for item in items:
            if item.get("latitude") is None:
                continue
            item["distanceMeters"] = distance_m(lat, lng, item["latitude"], item["longitude"])
            if item["distanceMeters"] <= radius:
                located.append(item)
        items = located
    sort = params.get("sort", ["NEWEST"])[0]
    if sort == "DISTANCE":
        items.sort(key=lambda i: i["distanceMeters"])
    elif sort == "OLDEST":
        items.sort(key=lambda i: i["createdAt"])
    else:
        items.sort(key=lambda i: i["createdAt"], reverse=True)
    page, size = int(params.get("page", ["0"])[0]), int(params.get("size", ["20"])[0])
    total = len(items)
    return {
        "items": items[page * size:(page + 1) * size],
        "page": page,
        "size": size,
        "totalElements": total,
        "totalPages": math.ceil(total / size) if total else 0,
        "sort": sort,
    }


def install_routes(page, requests):
    # Map tiles are external; block them so the test is hermetic and sends no location to a CDN.
    page.route(re.compile(r"https://tile\.openstreetmap\.org/.*"), lambda route: route.abort())
    def search(route):
        # Search is public: the frontend must never send the session token to it.
        assert "authorization" not in route.request.headers, "search request carried a bearer token"
        query = urllib.parse.urlparse(route.request.url).query
        route.fulfill(status=200, content_type="application/json", body=json.dumps(fake_search(query, requests)))

    def report(route):
        report_id = route.request.url.rsplit("/", 1)[-1]
        match = next((r for r in SEED["reports"] if r["id"] == report_id), None)
        if match is None:
            route.fulfill(status=404, body="{}")
        else:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(match))

    page.route(re.compile(r".*/api/search/reports\?.*"), search)
    page.route(re.compile(r".*/api/reports/[0-9a-f-]{36}$"), report)


def results(page):
    return page.locator(".search-results article.report-card")


def run():
    process, frontend = start_preview()
    requests = []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="es-EC")
            page = context.new_page()
            install_routes(page, requests)

            # Default listing: newest first, every seeded published report, unmapped ones listed.
            page.goto(frontend + "/reports")
            expect(page.get_by_role("heading", name="Reportes")).to_be_visible()
            expect(page.locator(".search-summary")).to_have_text(f"{len(SEED['reports'])} reportes encontrados")
            first_page = fake_search("sort=NEWEST&page=0&size=20", [])["items"]
            expect(page.locator(".search-map-marker")).to_have_count(sum(1 for r in first_page if r.get("latitude") is not None))
            print("PASS default listing and map markers")

            # Text search.
            page.get_by_role("searchbox", name="Buscar").fill(SEED["text_query"])
            page.get_by_role("button", name="Buscar", exact=True).click()
            expect(page).to_have_url(re.compile(r"[?&]q=" + re.escape(urllib.parse.quote_plus(SEED["text_query"]))))
            expect(results(page)).to_have_count(SEED["expected"]["text"])
            print("PASS text search")

            # Filters: clear text, then combine type and species.
            page.goto(frontend + "/reports")
            page.locator(".search-advanced summary").click()
            page.get_by_label("Perdido").check()
            page.get_by_label("Perro").check()
            page.get_by_role("button", name="Aplicar filtros").click()
            expect(page).to_have_url(re.compile(r"type=LOST.*species=DOG"))
            expect(results(page)).to_have_count(SEED["expected"]["lost_dogs"])
            print("PASS combined filters")

            # Geographic radius: click the map at the known centre, then sort by distance.
            page.goto(frontend + "/reports")
            page.wait_for_selector(".search-map-canvas.leaflet-container")
            page.goto(frontend + f"/reports?lat={CENTER['latitude']}&lng={CENTER['longitude']}&radius=2000")
            expect(results(page)).to_have_count(SEED["expected"]["within_2km"])
            expect(page.locator(".leaflet-overlay-pane path")).to_have_count(1)  # radius circle
            page.get_by_label("Ordenar por").select_option("DISTANCE")
            expect(page).to_have_url(re.compile(r"sort=DISTANCE"))
            expect(results(page).first).to_contain_text(SEED["expected"]["nearest_description"])
            last = requests[-1]
            assert last.get("radiusMeters") == ["2000"], last
            assert "nearLatitude" in last and last.get("sort") == ["DISTANCE"], last
            print("PASS radius search and distance sort")

            # Clicking the map moves the centre (manual location selection).
            canvas = page.locator(".search-map-canvas")
            box = canvas.bounding_box()
            page.mouse.click(box["x"] + box["width"] * 0.25, box["y"] + box["height"] * 0.25)
            expect(page).not_to_have_url(re.compile(re.escape(f"lat={CENTER['latitude']}&")))
            # The chosen centre is kept at public precision (at most 3 decimals) in the URL.
            expect(page).to_have_url(re.compile(r"lat=-?\d+(\.\d{1,3})?&lng=-?\d+(\.\d{1,3})?&"))
            print("PASS manual centre selection on the map")

            # Map interaction: a marker opens the report detail.
            page.goto(frontend + "/reports")
            marker = page.locator(".search-map-marker").first
            expect(marker).to_be_visible()
            marker.click()
            expect(page).to_have_url(re.compile(r"/reports/[0-9a-f-]{36}$"))
            expect(page.locator(".detail-card h1")).to_be_visible()
            print("PASS marker opens report detail")

            # Pagination: the seed exceeds one page of 20.
            page.goto(frontend + "/reports")
            expect(page.get_by_text(re.compile(r"Página 1 de \d+"))).to_be_visible()
            page.get_by_role("button", name="Siguiente").click()
            expect(page).to_have_url(re.compile(r"page=1"))
            expect(page.get_by_text(re.compile(r"Página 2 de \d+"))).to_be_visible()
            expect(results(page)).to_have_count(len(SEED["reports"]) - 20)
            page.go_back()
            expect(page.get_by_text(re.compile(r"Página 1 de \d+"))).to_be_visible()
            print("PASS pagination and history")

            # Responsive layout at a phone width without horizontal overflow.
            page.set_viewport_size({"width": 360, "height": 800})
            page.goto(frontend + "/reports")
            expect(results(page).first).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            print("PASS 360 px layout")

            # Error and retry states.
            page.unroute(re.compile(r".*/api/search/reports\?.*"))
            failures = {"count": 0}

            def flaky(route):
                failures["count"] += 1
                if failures["count"] == 1:
                    route.fulfill(status=503, body="{}")
                else:
                    route.fulfill(status=200, content_type="application/json",
                                  body=json.dumps(fake_search(urllib.parse.urlparse(route.request.url).query, requests)))

            page.route(re.compile(r".*/api/search/reports\?.*"), flaky)
            page.set_viewport_size({"width": 1280, "height": 900})
            page.goto(frontend + "/reports")
            expect(page.get_by_text(re.compile("no está disponible"))).to_be_visible()
            page.get_by_role("button", name="Reintentar").click()
            expect(results(page).first).to_be_visible()
            print("PASS service unavailable and retry")

            # Environments without the Search route fall back to the Reports listing, visibly.
            page.unroute(re.compile(r".*/api/search/reports\?.*"))
            page.route(re.compile(r".*/api/search/reports\?.*"), lambda route: route.fulfill(status=404, body="{}"))
            page.route(re.compile(r".*/api/reports\?page=.*"), lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps(SEED["reports"][:5])))
            page.goto(frontend + "/reports?q=perro")
            expect(page.get_by_text(re.compile("La búsqueda y los filtros no están disponibles"))).to_be_visible()
            expect(page.locator("article.report-card")).to_have_count(5)
            print("PASS fallback to the Reports listing without Search")

            browser.close()
    finally:
        stop(process)
    print("PASS: HM-50 search browser E2E (mocked backend)")


if __name__ == "__main__":
    run()
