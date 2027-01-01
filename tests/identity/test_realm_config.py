#!/usr/bin/env python3
"""Static contract tests for the version-controlled Keycloak realm."""

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
REALM_PATH = ROOT / "services" / "identity-service" / "realm" / "huellamap-realm.json"
AUDIENCES = ("search", "analytics", "organization", "enrichment", "deduplication")


class RealmConfigurationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.realm = json.loads(REALM_PATH.read_text(encoding="utf-8"))
        cls.clients = {client["clientId"]: client for client in cls.realm["clients"]}
        cls.service = cls.clients.pop("organization-service")
        cls.metrics = cls.clients.pop("observability")
        cls.scopes = {scope["name"]: scope for scope in cls.realm["clientScopes"]}

    def test_login_pages_use_spanish_by_default(self):
        self.assertTrue(self.realm["internationalizationEnabled"])
        self.assertEqual(self.realm["supportedLocales"], ["es"])
        self.assertEqual(self.realm["defaultLocale"], "es")

    def test_self_registration_and_default_user_role(self):
        self.assertEqual(self.realm["realm"], "huellamap")
        self.assertTrue(self.realm["enabled"])
        self.assertTrue(self.realm["registrationAllowed"])
        self.assertEqual(self.realm["defaultRole"]["name"], "USER")
        role_names = {role["name"] for role in self.realm["roles"]["realm"]}
        self.assertTrue({"USER", "ADMIN", "ORGANIZATION"}.issubset(role_names))
        self.assertNotEqual(self.realm["defaultRole"]["name"], "ADMIN")
        self.assertNotEqual(self.realm["defaultRole"]["name"], "ORGANIZATION")
        self.assertNotIn("users", self.realm)

    def test_token_and_session_policy(self):
        self.assertEqual(self.realm["accessTokenLifespan"], 300)
        self.assertEqual(self.realm["ssoSessionIdleTimeout"], 1800)
        self.assertEqual(self.realm["ssoSessionMaxLifespan"], 86400)
        self.assertTrue(self.realm["revokeRefreshToken"])
        self.assertEqual(self.realm["refreshTokenMaxReuse"], 0)

    def test_public_native_clients_require_authorization_code_and_pkce(self):
        expected = {
            "huellamap-android": {
                "callback": "com.huellamap.app://auth/callback",
                "logout": "com.huellamap.app://auth/logout",
            },
            "huellamap-desktop": {
                "callback": "http://127.0.0.1:49152/oauth/callback",
                "logout": "http://127.0.0.1:49152/oauth/logout",
            },
            "huellamap-web": {
                "redirects": [
                    "http://localhost:5173/oidc/callback",
                    "https://qa.huellamap.dynv6.net/oidc/callback",
                ],
                "origins": [
                    "http://localhost:5173",
                    "https://qa.huellamap.dynv6.net",
                ],
                "logout": "http://localhost:5173/##https://qa.huellamap.dynv6.net/",
            },
        }
        self.assertEqual(set(self.clients), set(expected))
        for client_id, uris in expected.items():
            with self.subTest(client=client_id):
                client = self.clients[client_id]
                self.assertTrue(client["publicClient"])
                self.assertTrue(client["standardFlowEnabled"])
                self.assertFalse(client["implicitFlowEnabled"])
                self.assertFalse(client["directAccessGrantsEnabled"])
                self.assertFalse(client["serviceAccountsEnabled"])
                self.assertEqual(client["attributes"]["pkce.code.challenge.method"], "S256")
                self.assertEqual(
                    client["attributes"]["post.logout.redirect.uris"],
                    uris["logout"],
                )
                self.assertNotIn("secret", client)
                self.assertNotIn("clientSecret", client)
                self.assertIn("reports-service-audience", client["defaultClientScopes"])
                self.assertEqual(set(client["optionalClientScopes"]),
                                 {f"{name}-service-audience" for name in AUDIENCES})
                self.assertNotIn("search-service-audience", client["defaultClientScopes"])
                self.assertNotIn("analytics-service-audience", client["defaultClientScopes"])
                self.assertNotIn("offline_access", client["defaultClientScopes"])
                self.assertNotIn("offline_access", client["optionalClientScopes"])
                self.assertFalse(any("*" in uri for uri in client["redirectUris"]))
                if client_id == "huellamap-web":
                    self.assertEqual(client["redirectUris"], uris["redirects"])
                    self.assertEqual(client["webOrigins"], uris["origins"])
                else:
                    self.assertEqual(client["redirectUris"], [uris["callback"]])
                    self.assertFalse(client["webOrigins"])

    def test_projection_audiences_are_access_token_only(self):
        for service in (f"{name}-service" for name in AUDIENCES):
            with self.subTest(service=service):
                mapper, = self.scopes[f"{service}-audience"]["protocolMappers"]
                self.assertEqual(mapper["protocolMapper"], "oidc-audience-mapper")
                self.assertEqual(mapper["config"]["included.custom.audience"], service)
                self.assertEqual(mapper["config"]["access.token.claim"], "true")
                self.assertEqual(mapper["config"]["id.token.claim"], "false")

    def test_the_service_account_is_disabled_and_has_no_secret_or_login(self):
        self.assertFalse(self.service["enabled"])
        self.assertFalse(self.service["publicClient"])
        self.assertTrue(self.service["serviceAccountsEnabled"])
        for flow in ("standardFlowEnabled", "implicitFlowEnabled", "directAccessGrantsEnabled"):
            self.assertFalse(self.service[flow])
        self.assertNotIn("secret", self.service)
        self.assertEqual(self.service["redirectUris"], [])
        self.assertEqual(self.service["defaultClientScopes"], ["basic", "roles", "reports-service-audience"])

    def test_the_metrics_account_is_disabled_and_its_token_is_limited(self):
        for field in ("enabled", "publicClient", "standardFlowEnabled", "implicitFlowEnabled", "directAccessGrantsEnabled", "fullScopeAllowed"):
            self.assertIs(self.metrics[field], False, field)
        self.assertTrue(self.metrics["serviceAccountsEnabled"])
        self.assertNotIn("secret", self.metrics)
        self.assertEqual(self.metrics["redirectUris"], [])
        self.assertEqual(self.metrics["optionalClientScopes"], [])
        self.assertEqual(self.metrics["defaultClientScopes"], ["basic", "roles", *(
            f"{name}-service-audience" for name in ("reports", "search", "analytics", "organization"))])
        self.assertTrue(set(self.metrics["defaultClientScopes"]).issubset(self.scopes))

    def test_reports_audience_is_added_only_to_access_tokens(self):
        scope = self.scopes["reports-service-audience"]
        mapper = scope["protocolMappers"][0]
        self.assertEqual(mapper["protocolMapper"], "oidc-audience-mapper")
        self.assertEqual(mapper["config"]["included.custom.audience"], "reports-service")
        self.assertEqual(mapper["config"]["access.token.claim"], "true")
        self.assertEqual(mapper["config"]["id.token.claim"], "false")

    def test_clients_only_reference_scopes_imported_with_the_realm(self):
        available = set(self.scopes)
        for client in self.clients.values():
            with self.subTest(client=client["clientId"]):
                self.assertTrue(set(client["defaultClientScopes"]).issubset(available))


if __name__ == "__main__":
    unittest.main(verbosity=2)
