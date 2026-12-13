package org.huellamap.analytics.config;

import org.junit.jupiter.api.Test;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.oauth2.core.OAuth2TokenValidator;
import org.springframework.security.oauth2.jwt.Jwt;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

class SecurityConfigTest {
    private static final String ISSUER = "http://localhost:8180/auth/realms/huellamap";
    private final OAuth2TokenValidator<Jwt> validator =
            SecurityConfig.validator(ISSUER, List.of("analytics-service", "reports-service"));

    private static Jwt token(String subject, List<String> audience, Map<String, Object> claims) {
        Jwt.Builder builder = Jwt.withTokenValue("t").header("alg", "RS256").issuer(ISSUER).subject(subject)
                .audience(audience).issuedAt(Instant.now().minusSeconds(5)).expiresAt(Instant.now().plusSeconds(300));
        claims.forEach(builder::claim);
        return builder.build();
    }

    @Test
    void acceptsTheAnalyticsAudienceAndTemporarilyTheReportsAudience() {
        String user = UUID.randomUUID().toString();

        assertThat(validator.validate(token(user, List.of("analytics-service"), Map.of())).hasErrors()).isFalse();
        assertThat(validator.validate(token(user, List.of("reports-service"), Map.of())).hasErrors()).isFalse();
        assertThat(validator.validate(token(user, List.of("account"), Map.of())).hasErrors()).isTrue();
        assertThat(validator.validate(token("service-account", List.of("analytics-service"), Map.of())).hasErrors()).isTrue();
    }

    @Test
    void mapsOnlyTheHuellaMapRealmRoles() {
        Jwt jwt = token(UUID.randomUUID().toString(), List.of("analytics-service"),
                Map.of("realm_access", Map.of("roles", List.of("ORGANIZATION", "offline_access", "uma_authorization"))));

        assertThat(SecurityConfig.roles(jwt)).extracting(GrantedAuthority::getAuthority)
                .containsExactly("ROLE_ORGANIZATION");
        assertThat(SecurityConfig.roles(token(UUID.randomUUID().toString(), List.of("x"), Map.of()))).isEmpty();
    }
}
