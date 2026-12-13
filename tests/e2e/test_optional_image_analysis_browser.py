"""Verify manual report creation in Chromium against the local disabled-Groq stack."""
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

import test_report_photos_browser as photos


def run():
    owner_account, _ = photos.provision_accounts()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        attempts = []
        report = None
        page.on("request", lambda request: attempts.append(True)
                if request.url.endswith("/api/reports/analyze-image") else None)
        try:
            photos.login(page, owner_account)
            page.get_by_role("link", name="Mis reportes").click()
            page.get_by_role("button", name="+ Nuevo reporte").click()
            form = page.locator("form.editor-card")
            path = form.locator("input[type=file]")
            path.set_input_files({
                "name": "manual.png", "mimeType": "image/png", "buffer": photos.reports_e2e.one_pixel_png(),
            })
            expect(form.get_by_text("un proveedor externo de IA", exact=False)).to_be_visible()
            expect(form.get_by_label(photos.CONSENT)).not_to_be_checked()
            assert not attempts, "Selecting a photo must not send it for analysis"
            marker = "HM33 manual fixture " + uuid4().hex[:8]
            form.get_by_label("Descripción").fill(marker)
            with page.expect_response(lambda response: response.url.endswith("/api/reports/analyze-image")) as analysis:
                form.get_by_role("button", name="Analizar fotografía con IA").click()
            assert analysis.value.status == 503, "This scenario requires disabled Groq in the local stack"
            assert attempts == [True]
            expect(form.get_by_text("Puedes completar el reporte manualmente.", exact=False)).to_be_visible()
            assert form.get_by_label("Descripción").input_value().startswith("HM33 manual fixture")
            expect(form.get_by_label(photos.CONSENT)).not_to_be_checked()
            form.get_by_label("Tamaño").fill("Mediano")
            form.get_by_label("Raza (opcional)").fill("Labrador retriever")
            form.get_by_label("Edad aproximada").fill("Adulto")
            form.get_by_label("Colores (separados por coma)").fill("café")
            with page.expect_response(lambda response: response.url.endswith("/api/reports")
                                      and response.request.method == "POST") as created:
                form.get_by_role("button", name="Publicar reporte").click()
            assert created.value.status == 201
            report = created.value.json()
            assert report["images"][0]["publicDisplay"] is False
            assert report["breed"] == "Labrador retriever"
            expect(page.get_by_text("Tu reporte se publicó correctamente.")).to_be_visible()
            expect(page.get_by_text("Raza indicada: Labrador retriever")).to_be_visible()
            page.get_by_role("button", name="Editar", exact=True).click()
            expect(form.get_by_label("Raza (opcional)")).to_have_value("Labrador retriever")
            form.get_by_label("Raza (opcional)").fill("Mestizo")
            form.get_by_role("button", name="Guardar cambios").click()
            expect(page.get_by_text("Raza indicada: Mestizo")).to_be_visible()
            public = browser.new_page()
            public.goto(photos.FRONTEND + "/reports/" + report["id"])
            expect(public.locator(".detail-item").filter(has_text="Raza indicada")).to_contain_text("Mestizo")
            public.goto(photos.FRONTEND + "/reports")
            card = public.locator("article.report-card", has_text=marker)
            expect(card.get_by_text("Raza indicada: Mestizo")).to_be_visible()
        finally:
            if report:
                photos.authenticated_status(page, "/api/reports/" + report["id"] + "/close", close=True)
            browser.close()
    print("PASS: optional Groq consent, safe disabled-provider fallback, manual report and private photo")


if __name__ == "__main__":
    run()
