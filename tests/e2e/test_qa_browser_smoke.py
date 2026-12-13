"""Read-only browser smoke for the canonical QA frontend and OIDC handoff."""
import argparse
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    origin = parser.parse_args().origin.rstrip("/")
    if origin != "https://qa.huellamap.dynv6.net":
        parser.error("Target must be the canonical QA HTTPS frontend")
    with sync_playwright() as browser:
        page = browser.chromium.launch().new_page()
        response = page.goto(f"{origin}/reports", wait_until="domcontentloaded", timeout=20000)
        assert response and response.ok, "Public reports page did not load"
        page.get_by_role("link", name="Iniciar sesión").click(timeout=10000)
        page.wait_for_url("**/protocol/openid-connect/auth?*", timeout=15000)
        issuer = urlsplit(page.url)
        assert f"{issuer.scheme}://{issuer.netloc}" == origin, "Keycloak origin differs from QA"
        expect(page.locator("#kc-login")).to_be_visible(timeout=10000)
    print("QA browser reached the canonical Keycloak login from public Reports.")


if __name__ == "__main__":
    main()
