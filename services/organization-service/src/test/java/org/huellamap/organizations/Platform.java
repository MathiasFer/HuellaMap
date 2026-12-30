package org.huellamap.organizations;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.nimbusds.jose.JOSEException;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.RSASSASigner;
import com.nimbusds.jose.jwk.JWKSet;
import com.nimbusds.jose.jwk.RSAKey;
import com.nimbusds.jose.jwk.gen.RSAKeyGenerator;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.Executors;

/** Keycloak, Reports, Search and the receiver of the webhooks, as this service sees them. */
final class Platform {
    record Webhook(String id, String event, String signature, String body) {
    }

    record Created(UUID id, String publisher, String organization, JsonNode report) {
    }

    static final ObjectMapper JSON = new ObjectMapper();
    final HttpServer server;
    final String url;
    final Map<String, Created> reports = new HashMap<>();
    final List<Webhook> webhooks = new CopyOnWriteArrayList<>();
    final List<String> searches = new CopyOnWriteArrayList<>();
    volatile List<Map<String, Object>> published = List.of();
    /** Calls to Reports that lose their answer after the report was created. */
    volatile int lostAnswers;
    volatile boolean reportsDown;
    volatile int webhookFailures;
    volatile Runnable beforeEachReport = () -> { };
    private final RSAKey key;

    Platform() {
        try {
            key = new RSAKeyGenerator(2048).keyID("test").algorithm(JWSAlgorithm.RS256).generate();
            server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        } catch (IOException | JOSEException exception) {
            throw new IllegalStateException(exception);
        }
        url = "http://127.0.0.1:" + server.getAddress().getPort();
        server.setExecutor(Executors.newCachedThreadPool(task -> {
            Thread thread = new Thread(task);
            thread.setDaemon(true);
            return thread;
        }));
        server.createContext("/jwks", exchange -> answer(exchange, 200, new JWKSet(key.toPublicJWK()).toString()));
        server.createContext("/token", exchange -> {
            exchange.getRequestBody().readAllBytes();
            answer(exchange, 200, "{\"access_token\":\"service\",\"expires_in\":300}");
        });
        server.createContext("/api/reports/organization-reports", this::createReport);
        server.createContext("/api/search/reports", this::search);
        server.createContext("/hook", exchange -> {
            String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            var headers = exchange.getRequestHeaders();
            webhooks.add(new Webhook(headers.getFirst("X-HuellaMap-Delivery"), headers.getFirst("X-HuellaMap-Event"),
                    headers.getFirst("X-HuellaMap-Signature"), body));
            answer(exchange, webhookFailures-- > 0 ? 500 : 204, null);
        });
        server.start();
    }

    /** Like the proposed operation: one report for each key, and 409 for a key with other content. */
    private synchronized void createReport(HttpExchange exchange) throws IOException {
        JsonNode body = JSON.readTree(exchange.getRequestBody());
        beforeEachReport.run();
        if (reportsDown || !"Bearer service".equals(exchange.getRequestHeaders().getFirst("Authorization"))) {
            answer(exchange, 503, "{}");
            return;
        }
        String idempotencyKey = exchange.getRequestHeaders().getFirst("Idempotency-Key");
        if (body.path("report").path("description").asText().contains("RECHAZAR")) {
            answer(exchange, 422, "{\"code\":\"INVALID\",\"errors\":[{\"field\":\"description\",\"code\":\"NOT_ALLOWED\"}]}");
            return;
        }
        Created created = reports.computeIfAbsent(idempotencyKey, ignored -> new Created(UUID.randomUUID(),
                body.path("publisherId").asText(), body.path("organizationId").asText(), body.path("report")));
        if (!created.report().equals(body.path("report")) || !created.publisher().equals(body.path("publisherId").asText())) {
            answer(exchange, 409, "{}");
        } else if (lostAnswers > 0) {
            lostAnswers--;
            exchange.close();
        } else {
            answer(exchange, 201, "{\"id\":\"" + created.id() + "\"}");
        }
    }

    private void search(HttpExchange exchange) throws IOException {
        String query = exchange.getRequestURI().getRawQuery();
        searches.add(URLDecoder.decode(query, StandardCharsets.UTF_8));
        int page = Integer.parseInt(query.replaceAll(".*page=(\\d+).*", "$1"));
        List<Map<String, Object>> all = published;
        int from = Math.min(page * 50, all.size());
        answer(exchange, 200, JSON.writeValueAsString(Map.of("items", all.subList(from, Math.min(from + 50, all.size())),
                "page", page, "size", 50, "totalElements", all.size(), "totalPages", (all.size() + 49) / 50, "sort", "NEWEST")));
    }

    String token(UUID account, String... roles) {
        return token(account, "organization-service", Instant.now().plusSeconds(300), roles);
    }

    String token(UUID account, String audience, Instant expiry, String... roles) {
        try {
            SignedJWT token = new SignedJWT(new JWSHeader.Builder(JWSAlgorithm.RS256).keyID("test").build(),
                    new JWTClaimsSet.Builder().issuer(url).subject(account.toString()).audience(audience)
                            .issueTime(new Date()).expirationTime(Date.from(expiry))
                            .claim("realm_access", Map.of("roles", new ArrayList<>(List.of(roles)))).build());
            token.sign(new RSASSASigner(key));
            return token.serialize();
        } catch (JOSEException exception) {
            throw new IllegalStateException(exception);
        }
    }

    private static void answer(HttpExchange exchange, int status, String body) throws IOException {
        exchange.getResponseHeaders().add("Content-Type", "application/json");
        byte[] bytes = body == null ? new byte[0] : body.getBytes(StandardCharsets.UTF_8);
        exchange.sendResponseHeaders(status, bytes.length == 0 ? -1 : bytes.length);
        if (bytes.length > 0) {
            exchange.getResponseBody().write(bytes);
        }
        exchange.close();
    }
}
