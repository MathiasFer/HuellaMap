package org.huellamap.reports.infrastructure;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestClientResponseException;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.time.Clock;
import java.time.Duration;
import java.util.Base64;
import java.util.Set;

/**
 * Adapter from the Reports Kafka contract to the reduced n8n webhook contract.
 *
 * <p>Every delivery carries a short-lived HS256 token in the Authorization header. n8n verifies the
 * token natively before it starts an execution. The token binds the event identifier and the
 * SHA-256 of the exact request body, so a captured token cannot authorize a different event.
 * A 2xx response counts only when the workflow confirms durable acceptance of the same event.
 */
@Component
public class N8nWebhookClient {
    static final String ISSUER = "huellamap-reports";
    static final String AUDIENCE = "huellamap-n8n";
    static final Duration TOKEN_LIFETIME = Duration.ofMinutes(5);
    private static final int MINIMUM_SECRET_LENGTH = 32;

    /**
     * Automation must not receive photographs, signed URLs, access tokens, contact data, private
     * exact locations, descriptions or internal actor identifiers. Only these non-sensitive
     * fields are forwarded even if the outbox payload grows in the future.
     */
    private static final Set<String> ALLOWED_PAYLOAD_FIELDS =
            Set.of("reportId", "type", "species", "reason", "status", "closureReason");

    private final RestClient client;
    private final ObjectMapper objectMapper;
    private final boolean enabled;
    private final String webhookUrl;
    private final byte[] signingKey;
    private final Clock clock;

    @Autowired
    public N8nWebhookClient(
            ObjectMapper objectMapper,
            @Value("${huellamap.events.n8n-enabled:false}") boolean enabled,
            @Value("${huellamap.events.n8n-webhook-url}") String webhookUrl,
            @Value("${huellamap.events.n8n-webhook-secret:}") String webhookSecret,
            @Value("${huellamap.events.n8n-allow-insecure-internal:false}") boolean allowInsecureInternal) {
        this(objectMapper, enabled, webhookUrl, webhookSecret, allowInsecureInternal, Clock.systemUTC());
    }

    N8nWebhookClient(ObjectMapper objectMapper, boolean enabled, String webhookUrl, String webhookSecret,
                     boolean allowInsecureInternal, Clock clock) {
        this.objectMapper = objectMapper;
        this.enabled = enabled;
        this.webhookUrl = webhookUrl;
        this.clock = clock;
        this.signingKey = webhookSecret == null ? new byte[0] : webhookSecret.getBytes(StandardCharsets.UTF_8);
        if (enabled) {
            URI uri;
            try {
                uri = URI.create(webhookUrl);
            } catch (IllegalArgumentException exception) {
                throw new IllegalStateException("The enabled n8n webhook URL is invalid.", exception);
            }
            boolean localHttp = "http".equalsIgnoreCase(uri.getScheme())
                    && ("localhost".equalsIgnoreCase(uri.getHost()) || "127.0.0.1".equals(uri.getHost()));
            if (uri.getHost() == null
                    || (!"https".equalsIgnoreCase(uri.getScheme()) && !localHttp && !allowInsecureInternal)) {
                throw new IllegalStateException(
                        "An enabled n8n webhook must use HTTPS outside loopback development."
                                + " Set the explicit internal-network opt-in only for the local Compose network.");
            }
            if (webhookSecret == null || webhookSecret.isBlank()) {
                throw new IllegalStateException("The enabled n8n webhook secret is not configured.");
            }
            if (webhookSecret.length() < MINIMUM_SECRET_LENGTH) {
                throw new IllegalStateException(
                        "The enabled n8n webhook secret must contain at least " + MINIMUM_SECRET_LENGTH + " characters.");
            }
        }
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(Duration.ofSeconds(3));
        factory.setReadTimeout(Duration.ofSeconds(15));
        this.client = RestClient.builder().requestFactory(factory).build();
    }

    /**
     * Delivers one event. Returns normally when n8n confirmed durable acceptance or when the event
     * is excluded from automation (snapshots). Throws {@link N8nDeliveryException} otherwise.
     */
    public void forward(ReportEventEnvelope event) {
        if (!enabled) {
            throw new IllegalStateException("The n8n webhook consumer is disabled.");
        }
        if ("ReportSnapshot".equals(event.eventType())) {
            // Snapshots reconcile projections and must never trigger automation, including recovery.
            return;
        }
        int schemaVersion = schemaVersion(event);
        String json;
        try {
            json = objectMapper.writeValueAsString(sanitize(event, schemaVersion));
        } catch (JsonProcessingException exception) {
            throw new IllegalStateException("Could not serialize the internal report event.", exception);
        }
        String response;
        try {
            response = client.post()
                    .uri(webhookUrl)
                    .header("Authorization", "Bearer " + token(event, json))
                    .header("Idempotency-Key", event.eventId().toString())
                    .contentType(MediaType.APPLICATION_JSON)
                    .body(json)
                    .retrieve()
                    .body(String.class);
        } catch (RestClientResponseException exception) {
            int status = exception.getStatusCode().value();
            throw new N8nDeliveryException(N8nDeliveryException.classify(status), status,
                    "n8n rejected the event with HTTP " + status + errorCode(exception.getResponseBodyAsString()) + ".");
        } catch (ResourceAccessException exception) {
            throw new N8nDeliveryException(N8nDeliveryException.Kind.UNAVAILABLE, null,
                    "n8n is unreachable: " + exception.getMostSpecificCause().getClass().getSimpleName() + ".", exception);
        } catch (RestClientException exception) {
            // A connection reset while n8n starts surfaces as a generic RestClientException with an
            // I/O cause. The outcome is unknown, so it is retried without consuming attempts; the
            // eventId deduplication makes a delivery that did reach n8n harmless.
            boolean io = exception.getMostSpecificCause() instanceof java.io.IOException;
            throw new N8nDeliveryException(io ? N8nDeliveryException.Kind.UNAVAILABLE : N8nDeliveryException.Kind.TRANSIENT,
                    null, "The internal n8n webhook delivery failed: "
                            + exception.getMostSpecificCause().getClass().getSimpleName() + ".", exception);
        }
        confirmAcceptance(event, response);
    }

    private int schemaVersion(ReportEventEnvelope event) {
        JsonNode version = event.payload() == null ? null : event.payload().get("schemaVersion");
        if (version == null || version.isNull()) {
            return 1;
        }
        if (version.isIntegralNumber() && version.canConvertToInt()
                && (version.intValue() == 1 || version.intValue() == 2)) {
            return version.intValue();
        }
        throw new N8nDeliveryException(N8nDeliveryException.Kind.PERMANENT, null,
                "Unsupported report event schema version for automation.");
    }

    private void confirmAcceptance(ReportEventEnvelope event, String response) {
        try {
            JsonNode body = response == null ? null : objectMapper.readTree(response);
            if (body != null && body.path("accepted").asBoolean(false)
                    && event.eventId().toString().equalsIgnoreCase(body.path("eventId").asText())) {
                return;
            }
        } catch (JsonProcessingException ignored) {
            // Fall through: an unparseable 2xx body is not a confirmation.
        }
        // n8n answers 200 with an empty body when a response-node workflow fails before its
        // response node, so an unconfirmed 2xx is a failed attempt, never an acceptance.
        throw new N8nDeliveryException(N8nDeliveryException.Kind.TRANSIENT, null,
                "n8n answered without confirming durable acceptance of the event.");
    }

    private String errorCode(String body) {
        try {
            String code = objectMapper.readTree(body).path("error").asText("");
            return code.matches("[a-z_]{1,64}") ? " (" + code + ")" : "";
        } catch (Exception ignored) {
            return "";
        }
    }

    String token(ReportEventEnvelope event, String body) {
        long now = clock.instant().getEpochSecond();
        ObjectNode header = objectMapper.createObjectNode().put("alg", "HS256").put("typ", "JWT");
        ObjectNode claims = objectMapper.createObjectNode()
                .put("iss", ISSUER)
                .put("aud", AUDIENCE)
                .put("iat", now)
                .put("exp", now + TOKEN_LIFETIME.toSeconds())
                .put("eventId", event.eventId().toString())
                .put("bodySha256", base64Url(sha256(body.getBytes(StandardCharsets.UTF_8))));
        try {
            String unsigned = base64Url(objectMapper.writeValueAsBytes(header)) + "."
                    + base64Url(objectMapper.writeValueAsBytes(claims));
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(signingKey, "HmacSHA256"));
            return unsigned + "." + base64Url(mac.doFinal(unsigned.getBytes(StandardCharsets.US_ASCII)));
        } catch (JsonProcessingException | GeneralSecurityException exception) {
            throw new IllegalStateException("Could not sign the internal n8n webhook request.", exception);
        }
    }

    private static byte[] sha256(byte[] value) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(value);
        } catch (GeneralSecurityException exception) {
            throw new IllegalStateException("SHA-256 is unavailable.", exception);
        }
    }

    private static String base64Url(byte[] value) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(value);
    }

    private ReportEventEnvelope sanitize(ReportEventEnvelope event, int schemaVersion) {
        ObjectNode sanitized = objectMapper.createObjectNode();
        JsonNode payload = event.payload();
        if (payload != null && payload.isObject()) {
            for (String field : ALLOWED_PAYLOAD_FIELDS) {
                JsonNode value = payload.get(field);
                if (value == null && !field.equals("reason") && !field.equals("reportId")) {
                    value = payload.path("report").get(field);
                }
                if (value != null && value.isTextual()) {
                    sanitized.set(field, value);
                }
            }
        }
        sanitized.put("reportId", event.aggregateId().toString());
        sanitized.put("schemaVersion", schemaVersion);
        return new ReportEventEnvelope(
                event.eventId(), event.aggregateId(), event.eventType(), event.occurredAt(), sanitized);
    }
}
