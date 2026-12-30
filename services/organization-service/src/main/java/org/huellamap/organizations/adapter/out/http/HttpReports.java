package org.huellamap.organizations.adapter.out.http;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonProperty;
import org.huellamap.organizations.application.Ports;
import org.huellamap.organizations.config.OrganizationProperties;
import org.huellamap.organizations.domain.ReportRow;
import org.huellamap.organizations.domain.RowError;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.web.client.RestClient;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * Client of the idempotent operation that Reports does not have yet (its own issue). The contract below is a
 * proposal, and BATCH_INGESTION_ENABLED stays off until Reports has it. POST /api/reports is never used,
 * because repeating it creates another report.
 */
@Component
public class HttpReports implements Ports.Reports {
    static final String PATH = "/api/reports/organization-reports";

    @JsonIgnoreProperties(ignoreUnknown = true)
    record Created(UUID id) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    record Problem(String code, List<RowError> errors) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    record Token(@JsonProperty("access_token") String value, @JsonProperty("expires_in") long seconds) {
        @Override
        public String toString() {
            return "Token[]";
        }
    }

    private final RestClient http = HttpClients.rest();
    private final OrganizationProperties.Reports target;
    private String token;
    private Instant renewAt = Instant.MIN;

    public HttpReports(OrganizationProperties properties) {
        this.target = properties.reports();
        if (properties.batches().enabled() && java.util.stream.Stream.of(target.url(), target.tokenUrl(),
                target.clientId(), target.clientSecret()).anyMatch(value -> value == null || value.isBlank())) {
            throw new IllegalArgumentException("Batches need REPORTS_API_URL, SERVICE_TOKEN_URL, SERVICE_CLIENT_ID and SERVICE_CLIENT_SECRET.");
        }
    }

    @Override
    public Result create(UUID key, UUID publisherId, UUID organizationId, ReportRow row) {
        return http.post().uri(target.url() + PATH).contentType(MediaType.APPLICATION_JSON)
                .header("Authorization", "Bearer " + token()).header("Idempotency-Key", key.toString())
                .body(Map.of("publisherId", publisherId, "organizationId", organizationId, "report", row))
                .exchange((request, response) -> {
                    HttpStatusCode status = response.getStatusCode();
                    if (status.is2xxSuccessful()) {
                        Created created = response.bodyTo(Created.class);
                        if (created == null || created.id() == null) {
                            throw new IllegalStateException("Reports answered without an identifier");
                        }
                        return new Result(created.id(), List.of());
                    }
                    // Only an answer about the row itself is final. The rest is tried again.
                    if (status.value() == 400 || status.value() == 409 || status.value() == 422) {
                        return new Result(null, errors(response.bodyTo(Problem.class)));
                    }
                    if (status.value() == 401) {
                        forgetToken();
                    }
                    throw new IllegalStateException("Reports answered " + status.value());
                });
    }

    private static List<RowError> errors(Problem problem) {
        if (problem != null && problem.errors() != null && !problem.errors().isEmpty()) {
            return problem.errors();
        }
        return List.of(new RowError(null, problem == null || problem.code() == null ? "REJECTED_BY_REPORTS" : problem.code()));
    }

    /** Client credentials of Keycloak: the service is not any user. */
    private synchronized String token() {
        if (Instant.now().isAfter(renewAt)) {
            var form = new LinkedMultiValueMap<String, String>();
            form.add("grant_type", "client_credentials");
            form.add("client_id", target.clientId());
            form.add("client_secret", target.clientSecret());
            Token answer = http.post().uri(target.tokenUrl()).contentType(MediaType.APPLICATION_FORM_URLENCODED)
                    .body(form).retrieve().body(Token.class);
            token = java.util.Objects.requireNonNull(answer).value();
            renewAt = Instant.now().plusSeconds(answer.seconds() - 30);
        }
        return token;
    }

    private synchronized void forgetToken() {
        renewAt = Instant.MIN;
    }
}
