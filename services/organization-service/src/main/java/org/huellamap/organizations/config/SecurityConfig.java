package org.huellamap.organizations.config;

import org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.web.cors.CorsConfiguration;
import org.springframework.web.cors.UrlBasedCorsConfigurationSource;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.security.authentication.AbstractAuthenticationToken;
import org.springframework.security.authorization.AuthenticatedAuthorizationManager;
import org.springframework.security.authorization.AuthorityAuthorizationManager;
import org.springframework.security.authorization.AuthorizationManager;
import org.springframework.security.authorization.AuthorizationManagers;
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
import org.springframework.security.web.access.intercept.RequestAuthorizationContext;

import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

/**
 * Same JWT rules as Reports (Keycloak issuer, JWKS, audience, UUID subject). Every operation needs a token.
 * Membership and approval are not in the token: the use cases read them from the database.
 */
@Configuration
@ConditionalOnWebApplication(type = ConditionalOnWebApplication.Type.SERVLET)
public class SecurityConfig {
    /** Realm role of the service account of Prometheus. It reads the metrics and nothing else. */
    static final String METRICS = "METRICS_READER";
    private static final Set<Object> MAPPED_ROLES = Set.of("USER", "ADMIN", "ORGANIZATION", METRICS);
    private static final AuthorizationManager<RequestAuthorizationContext> PEOPLE = AuthorizationManagers.allOf(
            AuthenticatedAuthorizationManager.authenticated(), AuthorizationManagers.not(AuthorityAuthorizationManager.hasRole(METRICS)));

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
        configuration.setAllowedMethods(List.of("GET", "POST", "PUT", "DELETE"));
        configuration.setAllowedHeaders(List.of("Authorization", "Content-Type"));
        configuration.setMaxAge(600L);
        source.registerCorsConfiguration("/api/organizations/**", configuration);
        return source;
    }

    @Bean
    SecurityFilterChain securityFilterChain(HttpSecurity http, OrganizationProperties properties) throws Exception {
        return http
                .cors(org.springframework.security.config.Customizer.withDefaults())
                .csrf(csrf -> csrf.disable())
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(authorize -> authorize
                        .requestMatchers("/actuator/prometheus").hasRole(METRICS)
                        .requestMatchers("/actuator/health", "/actuator/health/**", "/actuator/info", "/error").permitAll()
                        .requestMatchers(HttpMethod.GET, "/v3/api-docs", "/v3/api-docs/**",
                                "/swagger-ui.html", "/swagger-ui/**").permitAll()
                        .requestMatchers("/api/organizations/admin/**", "/actuator/metrics/**").hasRole("ADMIN")
                        .requestMatchers("/api/organizations", "/api/organizations/**").access(PEOPLE)
                        .anyRequest().denyAll())
                .oauth2ResourceServer(resourceServer -> resourceServer.jwt(jwt ->
                        jwt.jwtAuthenticationConverter(SecurityConfig::authentication)))
                .build();
    }

    @Bean
    JwtDecoder jwtDecoder(OrganizationProperties properties) {
        OrganizationProperties.Security security = properties.security();
        String jwksUri = security.jwksUri() == null || security.jwksUri().isBlank()
                ? security.issuer() + "/protocol/openid-connect/certs"
                : security.jwksUri();
        NimbusJwtDecoder decoder = NimbusJwtDecoder.withJwkSetUri(jwksUri).build();
        decoder.setJwtValidator(validator(security.issuer(), security.audiences()));
        return decoder;
    }

    /** Realm roles of Keycloak. Any other claim gives no permission. */
    static AbstractAuthenticationToken authentication(Jwt token) {
        Object access = token.getClaims().get("realm_access");
        List<GrantedAuthority> roles = access instanceof Map<?, ?> claims && claims.get("roles") instanceof List<?> names
                ? names.stream().filter(MAPPED_ROLES::contains)
                        .<GrantedAuthority>map(name -> new SimpleGrantedAuthority("ROLE_" + name)).toList()
                : List.of();
        return new JwtAuthenticationToken(token, roles);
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

    private static boolean hasUuidSubject(Jwt token) {
        try {
            UUID.fromString(token.getSubject());
            return true;
        } catch (IllegalArgumentException | NullPointerException exception) {
            return false;
        }
    }
}
