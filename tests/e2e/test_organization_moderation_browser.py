"""HM-73 browser end-to-end test of the Organization and ADMIN moderation screens, against a MOCKED backend.

The production build runs in Chromium (Vite preview on a dynamic port) with synthetic sessions and unsigned tokens. The
fakes keep state, so a decision or a batch changes what the next page shows. It checks navigation by role, the business
flows and the phone width. It is not a test of the services or of Keycloak.

Usage (after ``npm run build`` in ``frontend``):
    python tests/e2e/test_organization_moderation_browser.py
"""
import json
import re
import urllib.parse

from playwright.sync_api import expect, sync_playwright

from test_analytics_browser import new_page, token
from test_search_browser import start_preview, stop

ORG = "10000000-0000-4000-8000-000000000001"
POST = "50000000-0000-4000-8000-000000000001"
EXPORT = "40000000-0000-4000-8000-000000000001"
NOW = "2026-12-30T12:00:00Z"
AUDIENCES = ["reports-service", "organization-service"]


class FakeApi:
    def __init__(self, roles):
        self.roles = roles
        self.organization = {"id": ORG, "name": "Refugio Sintético", "kind": "SHELTER", "locality": "Quito", "website": None,
                             "about": None, "status": "PENDING", "webhookConfigured": False, "createdAt": NOW}
        self.batch, self.exports, self.polls, self.seen = None, [], 0, []
        self.post = {"postId": POST, "revision": 2, "state": "PENDING", "needsReview": True, "result": "NEW",
                     "reasons": ["low_relevance"], "matches": [], "proposal": {"type": "LOST", "species": "DOG", "colors": []},
                     "sources": [{"platform": "FACEBOOK", "url": "https://www.facebook.com/groups/1/posts/2/", "publishedAt": NOW}],
                     "receivedAt": NOW, "decisions": []}

    def answer(self, route):
        request = route.request
        path = urllib.parse.urlparse(request.url).path
        self.seen.append((request.method, path))
        status, body = self.reply(request.method, path, request)
        if isinstance(body, str):
            route.fulfill(status=status, content_type="text/csv", body=body)
        else:
            route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

    def reply(self, method, path, request):
        if path.startswith("/api/reports/admin/external-posts"):
            if "ADMIN" not in self.roles:
                return 403, {}
            if path.endswith("/settings"):
                return 200, {"autoPublish": False, "allowed": False}
            if path.endswith("/decisions"):
                decision = request.post_data_json
                assert decision["action"] == "REJECT" and decision["revision"] == 2 and decision["note"], decision
                self.post.update(state="REJECTED", needsReview=False, decisions=[
                    {"action": "REJECT", "automatic": False, "note": decision["note"], "createdAt": NOW}])
                return 200, self.post
            if path.endswith(POST):
                return 200, self.post
            return 200, [self.post] if ("state=" + self.post["state"] in request.url or self.post["needsReview"]) else []
        rest = path.removeprefix("/api/organizations")
        if rest == "/mine":
            return 200, [self.organization]
        if rest == "/admin":
            return 200, [self.organization] if f"status={self.organization['status']}" in request.url else []
        if rest == f"/admin/{ORG}/status":
            self.organization["status"] = request.post_data_json["status"]
            return 200, self.organization
        if rest == f"/{ORG}":
            return 200, self.organization
        if rest == f"/{ORG}/members":
            return 200, [{"accountId": "synthetic-user", "role": "OWNER", "joinedAt": NOW}]
        if "ORGANIZATION" not in self.roles:
            return 403, {"code": "ROLE_REQUIRED"}
        if rest == f"/{ORG}/quota":
            return 200, {name: {"used": 0, "limit": 20} for name in ("BATCHES", "BATCH_ROWS", "EXPORTS")}
        if rest.startswith(f"/{ORG}/batches/") and method == "PUT":
            self.batch = {"id": rest.rsplit("/", 1)[1], "status": "PROCESSING", "total": 200, "created": 40, "rejected": 0,
                          "pending": 160, "createdAt": NOW, "finishedAt": None}
            return 202, self.batch
        if rest == f"/{ORG}/batches":
            self.polls += 1
            if self.batch and self.polls > 2:
                self.batch.update(status="COMPLETED", created=190, rejected=10, pending=0)
            return 200, [self.batch] if self.batch else []
        if rest.endswith("/rows"):
            return 200, [{"row": 21, "status": "REJECTED", "reportId": None, "errors": [{"field": "type", "code": "NOT_ALLOWED"}]}]
        if rest == f"/{ORG}/exports" and method == "POST":
            self.exports = [{"id": EXPORT, "status": "READY", "items": 2, "truncated": False, "createdAt": NOW,
                             "finishedAt": NOW, "filters": request.post_data_json}]
            return 202, self.exports[0]
        if rest == f"/{ORG}/exports":
            return 200, self.exports
        if rest.endswith("/file"):
            return 200, "id,type\n1,FOUND\n"
        return 404, {"code": "NOT_FOUND"}


def signed_in(browser, frontend, roles):
    api = FakeApi(roles)
    context, page = new_page(browser, frontend, token({"aud": AUDIENCES, "realm_access": {"roles": roles}}),
                             lambda _request: (404, {}), [])
    page.route(re.compile(r".*/api/(organizations|reports).*"), api.answer)
    return context, page, api


def fits(page):
    page.set_viewport_size({"width": 360, "height": 740})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"sideways scroll in {page.url}"
    page.set_viewport_size({"width": 1280, "height": 900})


def header_fits(page):
    """The header must fit at every width between a phone and a desktop, also with the longest account name."""
    page.locator(".account-name").evaluate("node => { node.textContent = 'Nombre de cuenta muy largo de prueba' }")
    wide = []
    for width in sorted([*range(320, 1321, 20), 801, 1001, 1241]):
        page.set_viewport_size({"width": width, "height": 740})
        if page.evaluate("document.documentElement.scrollWidth > innerWidth"):
            wide.append(width)
    assert not wide, f"sideways scroll in the header at {wide} px"
    page.set_viewport_size({"width": 1280, "height": 900})


def run():
    process, frontend = start_preview()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)

            context, page, api = signed_in(browser, frontend, ["USER"])
            page.goto(frontend + "/organizations")
            expect(page.get_by_text("Refugio Sintético")).to_be_visible()
            nav = page.get_by_role("navigation", name="Navegación principal")
            for name in ("Organización", "Administración"):
                expect(nav.get_by_role("link", name=name)).to_have_count(0)
            api.organization["status"] = "APPROVED"
            page.goto(f"{frontend}/organizations/{ORG}?seccion=lotes")
            expect(page.get_by_text("todavía no tiene el rol de organización")).to_be_visible()
            expect(page.get_by_role("button", name="Lotes")).to_have_count(0)
            for path in ("/admin/external-posts", f"/admin/external-posts/{POST}", "/admin/organizations"):
                page.goto(frontend + path)
                expect(page.get_by_text("solo para administradores")).to_be_visible()
            assert not any("admin" in path or "batches" in path for _, path in api.seen), api.seen
            assert nav.get_by_role("link", name="Estadísticas").count() == 1
            header_fits(page)
            context.close()
            for roles in (["ORGANIZATION"], ["ADMIN"], ["USER", "ORGANIZATION", "ADMIN"]):
                context, page, _ = signed_in(browser, frontend, roles)
                page.goto(frontend + "/organizations")
                expect(page.get_by_text("Refugio Sintético")).to_be_visible()
                header_fits(page)
                context.close()
            print("PASS the header fits at every width for each role")
            print("PASS a normal user sees neither operations nor administration")

            context, page, api = signed_in(browser, frontend, ["ADMIN"])
            page.goto(frontend + "/admin/organizations")
            page.get_by_label("Motivo de la decisión").fill("Documentos revisados")
            page.get_by_role("button", name="Aprobar").click()
            expect(page.get_by_text("Refugio Sintético: aprobada.")).to_be_visible()
            page.get_by_role("link", name="Publicaciones externas").click()
            expect(page.get_by_text("La publicación automática está desactivada")).to_be_visible()
            fits(page)
            page.get_by_role("link", name="Perdido · Perro").click()
            page.get_by_text("Rechazar", exact=True).first.click()
            page.get_by_label("Motivo de la decisión").fill("No trata de una mascota")
            fits(page)
            page.get_by_role("button", name="Rechazar").click()
            expect(page.get_by_text("Decisión guardada: rechazar.")).to_be_visible()
            expect(page.get_by_text("Esta publicación ya no admite decisiones.")).to_be_visible()
            page.get_by_role("link", name="← Volver a la lista").click()
            expect(page.get_by_text("No hay publicaciones en esta lista.")).to_be_visible()
            context.close()
            print("PASS an administrator approves an organization and rejects a candidate")

            context, page, api = signed_in(browser, frontend, ["USER", "ORGANIZATION"])
            api.organization["status"] = "APPROVED"
            page.goto(frontend + "/organizations")
            page.get_by_role("link", name="Refugio Sintético").click()
            page.get_by_label("Archivo CSV").set_input_files({"name": "lote.csv", "mimeType": "text/csv", "buffer": b"type\nLOST\n"})
            page.get_by_role("button", name="Enviar lote").click()
            expect(page.get_by_text("Recibimos el archivo")).to_be_visible()
            expect(page.get_by_text("190 de 200 reportes publicados · 10 filas con errores")).to_be_visible(timeout=15_000)
            page.get_by_text("Ver filas con errores").click()
            expect(page.get_by_text("tipo: el valor no es admitido")).to_be_visible()
            fits(page)
            page.get_by_role("button", name="Exportaciones").click()
            page.get_by_text("Encontrado", exact=True).click()
            page.get_by_role("button", name="Pedir exportación").click()
            with page.expect_download() as download:
                page.get_by_role("button", name="Descargar CSV").click()
            assert download.value.suggested_filename == f"huellamap-{EXPORT}.csv"
            assert open(download.value.path(), encoding="utf-8").read().startswith("id,type")
            fits(page)
            context.close()
            print("PASS an organization uploads a batch, sees its progress and downloads an export")
            browser.close()
    finally:
        stop(process)


if __name__ == "__main__":
    run()
