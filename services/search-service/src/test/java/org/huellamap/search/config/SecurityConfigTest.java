package org.huellamap.search.config;

import org.junit.jupiter.api.Test;
import org.springframework.security.oauth2.core.OAuth2TokenValidator;
import org.springframework.security.oauth2.jwt.Jwt;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

class SecurityConfigTest {
    private static final String ISSUER = "https://qa.example/auth/realms/huellamap";
    private final OAuth2TokenValidator<Jwt> validator =
            SecurityConfig.validator(ISSUER, List.of("search-service", "reports-service"));

    private static Jwt token(String issuer, List<String> audience, String subject, Instant expiresAt) {
        return Jwt.withTokenValue("t").header("alg", "RS256")
                .issuer(issuer).audience(audience).subject(subject)
                .issuedAt(expiresAt.minusSeconds(300)).expiresAt(expiresAt).build();
    }

    @Test
    void acceptsExistingReportsAudienceAndFutureSearchAudience() {
        Instant later = Instant.now().plusSeconds(120);
        String subject = UUID.randomUUID().toString();

        assertThat(validator.validate(token(ISSUER, List.of("reports-service"), subject, later)).hasErrors()).isFalse();
        assertThat(validator.validate(token(ISSUER, List.of("account", "search-service"), subject, later)).hasErrors()).isFalse();
    }

    @Test
    void rejectsWrongIssuerAudienceSubjectOrExpiry() {
        Instant later = Instant.now().plusSeconds(120);
        String subject = UUID.randomUUID().toString();

        assertThat(validator.validate(token("https://evil/realms/x", List.of("reports-service"), subject, later)).hasErrors()).isTrue();
        assertThat(validator.validate(token(ISSUER, List.of("account"), subject, later)).hasErrors()).isTrue();
        assertThat(validator.validate(token(ISSUER, List.of("reports-service"), "service-account", later)).hasErrors()).isTrue();
        assertThat(validator.validate(token(ISSUER, List.of("reports-service"), subject, Instant.now().minusSeconds(600))).hasErrors()).isTrue();
    }
    /**
     * Temporary compatibility: until Identity issues a search-service audience, tokens minted for
     * the Reports client are accepted. The default includes reports-service; setting
     * OIDC_AUDIENCES=search-service ends the compatibility window without a code change.
     */
    @Test
    void reportsAudienceIsAcceptedByDefaultAndCanBeWithdrawnByConfiguration() {
        SearchProperties defaults = new org.springframework.boot.context.properties.bind.Binder(
                new org.springframework.boot.context.properties.source.MapConfigurationPropertySource(java.util.Map.of()))
                .bindOrCreate("huellamap.search", SearchProperties.class);
        assertThat(defaults.security().audiences()).containsExactly("search-service", "reports-service");

        OAuth2TokenValidator<Jwt> searchOnly = SecurityConfig.validator(ISSUER, List.of("search-service"));
        Instant later = Instant.now().plusSeconds(120);
        String subject = UUID.randomUUID().toString();
        assertThat(searchOnly.validate(token(ISSUER, List.of("reports-service"), subject, later)).hasErrors()).isTrue();
        assertThat(searchOnly.validate(token(ISSUER, List.of("search-service"), subject, later)).hasErrors()).isFalse();
    }

    @Test
    void onlyTheRoleOfPrometheusGivesAnAuthority() {
        String user = UUID.randomUUID().toString();
        for (Object access : new Object[]{java.util.Map.of("roles", List.of("ADMIN", "USER")), java.util.Map.of(), "METRICS_READER"}) {
            assertThat(SecurityConfig.authentication(Jwt.withTokenValue("t").header("alg", "RS256").subject(user).claim("realm_access", access).build()).getAuthorities()).isEmpty();
        }
        var access = java.util.Map.<String, Object>of("roles", List.of("ADMIN", "METRICS_READER"));
        assertThat(SecurityConfig.authentication(Jwt.withTokenValue("t").header("alg", "RS256").subject(user).claim("realm_access", access).build()).getAuthorities()).extracting(Object::toString)
                .containsExactly("ROLE_METRICS_READER");
    }
}
