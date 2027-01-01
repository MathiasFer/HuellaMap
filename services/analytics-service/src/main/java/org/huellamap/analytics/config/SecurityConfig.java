package org.huellamap.analytics.config;

import org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.web.cors.CorsConfiguration;
import org.springframework.web.cors.UrlBasedCorsConfigurationSource;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.security.authentication.AbstractAuthenticationToken;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.oauth2.core.OAuth2Error;
import org.springframework.security.oauth2.core.OAuth2TokenValidator;
import org.springframework.security.oauth2.core.OAuth2TokenValidatorResult;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.jwt.JwtValidators;
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.security.web.SecurityFilterChain;

import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

/**
 * JWT rules shared with Reports: Keycloak issuer, JWKS, accepted audience and UUID subject.
 *
 * <p>Indicators are not public. Closure reasons, removal counts and resolution times are not
 * shown anywhere in the public Reports API, so they require an account with the USER, ORGANIZATION or
 * ADMIN realm role. A technical account without them stays out. The figures and their privacy
 * protection are the same for the three roles. Quarantine operations require ADMIN.
 * Health, info and the API description are anonymous; anything not listed is denied.
 */
@Configuration
@ConditionalOnWebApplication(type = ConditionalOnWebApplication.Type.SERVLET)
public class SecurityConfig {
    /** Realm role of the service account of Prometheus. It reads the metrics and nothing else. */
    static final String METRICS = "METRICS_READER";
    static final Set<String> MAPPED_ROLES = Set.of("USER", "ADMIN", "ORGANIZATION", METRICS);

    @Bean
    UrlBasedCorsConfigurationSource corsConfigurationSource(@Value("${API_CORS_ORIGINS:}") String origins) {
        var source = new UrlBasedCorsConfigurationSource();
        var configuration = new CorsConfiguration();
        var allowed = java.util.Arrays.stream(origins.split(",")).map(String::trim)
                .filter(origin -> !origin.isEmpty()).toList();
        if (allowed.stream().anyMatch(origin -> !origin.matches("https://[a-zA-Z0-9.-]+(:[0-9]+)?"))) {
            throw new IllegalArgumentException("API_CORS_ORIGINS must contain explicit HTTPS origins.");
        }
        configuration.setAllowedOrigins(allowed);
        configuration.setAllowedMethods(List.of("GET"));
        configuration.setAllowedHeaders(List.of("Authorization", "Content-Type"));
        configuration.setMaxAge(600L);
        source.registerCorsConfiguration("/api/analytics/reports/*", configuration);
        return source;
    }

    @Bean
    SecurityFilterChain securityFilterChain(HttpSecurity http) throws Exception {
        return http
                .cors(org.springframework.security.config.Customizer.withDefaults())
                .csrf(csrf -> csrf.disable())
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(authorize -> authorize
                        // The consumer group shows details (paused partitions, failure category).
                        .requestMatchers("/actuator/health/consumer", "/actuator/health/consumer/**").hasRole("ADMIN")
                        .requestMatchers("/actuator/health", "/actuator/health/**", "/actuator/info", "/error").permitAll()
                        .requestMatchers(HttpMethod.GET, "/v3/api-docs", "/v3/api-docs/**",
                                "/swagger-ui.html", "/swagger-ui/**").permitAll()
                        .requestMatchers("/api/analytics/admin/**").hasRole("ADMIN")
                        .requestMatchers(HttpMethod.GET, "/api/analytics/reports/**")
                                .hasAnyRole("USER", "ORGANIZATION", "ADMIN")
                        .requestMatchers("/actuator/prometheus").hasRole(METRICS)
                        .requestMatchers("/actuator/**").hasRole("ADMIN")
                        .anyRequest().denyAll())
                .oauth2ResourceServer(resourceServer -> resourceServer.jwt(jwt ->
                        jwt.jwtAuthenticationConverter(SecurityConfig::authentication)))
                .build();
    }

    @Bean
    JwtDecoder jwtDecoder(AnalyticsProperties properties) {
        AnalyticsProperties.Security security = properties.security();
        String jwksUri = security.jwksUri() == null || security.jwksUri().isBlank()
                ? security.issuer() + "/protocol/openid-connect/certs"
                : security.jwksUri();
        NimbusJwtDecoder decoder = NimbusJwtDecoder.withJwkSetUri(jwksUri).build();
        decoder.setJwtValidator(validator(security.issuer(), security.audiences()));
        return decoder;
    }

    static OAuth2TokenValidator<Jwt> validator(String issuer, List<String> audiences) {
        OAuth2TokenValidator<Jwt> issuerAndTime = JwtValidators.createDefaultWithIssuer(issuer);
        return token -> {
            OAuth2TokenValidatorResult base = issuerAndTime.validate(token);
            if (base.hasErrors()) {
                return base;
            }
            boolean audienceAccepted = token.getAudience() != null
                    && token.getAudience().stream().anyMatch(audiences::contains);
            if (audienceAccepted && hasUuidSubject(token)) {
                return OAuth2TokenValidatorResult.success();
            }
            return OAuth2TokenValidatorResult.failure(new OAuth2Error(
                    "invalid_token", "Required audience or UUID subject is missing.", null));
        };
    }

    /** Keycloak realm roles, limited to the roles of HuellaMap, as {@code ROLE_<name>}. */
    static AbstractAuthenticationToken authentication(Jwt jwt) {
        return new JwtAuthenticationToken(jwt, roles(jwt), jwt.getSubject());
    }

    static Collection<GrantedAuthority> roles(Jwt jwt) {
        Object realmAccess = jwt.getClaims().get("realm_access");
        if (realmAccess instanceof Map<?, ?> claims && claims.get("roles") instanceof List<?> roles) {
            return roles.stream()
                    .filter(String.class::isInstance)
                    .map(String.class::cast)
                    .filter(MAPPED_ROLES::contains)
                    .map(role -> (GrantedAuthority) new SimpleGrantedAuthority("ROLE_" + role))
                    .toList();
        }
        return List.of();
    }

    private static boolean hasUuidSubject(Jwt token) {
        try {
            UUID.fromString(token.getSubject());
            return true;
        } catch (IllegalArgumentException | NullPointerException exception) {
            return false;
        }
    }
}
