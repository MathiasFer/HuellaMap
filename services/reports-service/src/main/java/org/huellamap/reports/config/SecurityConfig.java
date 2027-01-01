package org.huellamap.reports.config;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.convert.converter.Converter;
import org.springframework.http.HttpMethod;
import org.springframework.security.authentication.AbstractAuthenticationToken;
import org.springframework.security.authorization.AuthenticatedAuthorizationManager;
import org.springframework.security.authorization.AuthorityAuthorizationManager;
import org.springframework.security.authorization.AuthorizationManager;
import org.springframework.security.authorization.AuthorizationManagers;
import org.springframework.security.config.annotation.method.configuration.EnableMethodSecurity;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.oauth2.core.OAuth2Error;
import org.springframework.security.oauth2.core.OAuth2TokenValidator;
import org.springframework.security.oauth2.core.OAuth2TokenValidatorResult;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.jwt.JwtValidators;
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationConverter;
import org.springframework.security.oauth2.server.resource.authentication.JwtGrantedAuthoritiesConverter;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.access.intercept.RequestAuthorizationContext;

import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.time.Instant;

@Configuration
@EnableMethodSecurity
public class SecurityConfig {
    /** Realm role of the service account of the Organization Service. It is not for people. */
    static final String SERVICE = "ORGANIZATION_SERVICE";
    /** Realm role of the service account of Prometheus. It reads the metrics and nothing else. */
    static final String METRICS = "METRICS_READER";
    private static final AuthorizationManager<RequestAuthorizationContext> PEOPLE = AuthorizationManagers.allOf(
            AuthenticatedAuthorizationManager.authenticated(), AuthorizationManagers.not(AuthorityAuthorizationManager.hasAnyRole(SERVICE, METRICS)));

    @Bean
    SecurityFilterChain securityFilterChain(HttpSecurity http) throws Exception {
        return http
                .csrf(csrf -> csrf.disable())
                .authorizeHttpRequests(authorize -> authorize
                        .requestMatchers("/actuator/prometheus").hasRole(METRICS)
                        .requestMatchers("/actuator/health/**").permitAll()
                        .requestMatchers(HttpMethod.GET, "/api/reports/mine").access(PEOPLE)
                        .requestMatchers(HttpMethod.GET, "/api/reports", "/api/reports/{reportId}",
                                "/api/reports/{reportId}/images/{imageId}/public-url",
                                "/api/geocoding/search", "/api/geocoding/reverse").permitAll()
                        .requestMatchers(HttpMethod.POST, "/api/reports/organization-reports").hasRole(SERVICE)
                        // The account of the Organization Service only has that operation and what is public.
                        .anyRequest().access(PEOPLE))
                .oauth2ResourceServer(resourceServer -> resourceServer.jwt(jwt -> jwt.jwtAuthenticationConverter(jwtAuthenticationConverter())))
                .build();
    }

    @Bean
    JwtDecoder jwtDecoder(
            @Value("${huellamap.security.issuer}") String issuer,
            @Value("${huellamap.security.jwks-uri:}") String configuredJwksUri,
            @Value("${huellamap.security.audience}") String audience) {
        String jwksUri = configuredJwksUri.isBlank()
                ? issuer + "/protocol/openid-connect/certs"
                : configuredJwksUri;
        NimbusJwtDecoder decoder = NimbusJwtDecoder.withJwkSetUri(jwksUri).build();
        OAuth2TokenValidator<Jwt> issuerAndTime = JwtValidators.createDefaultWithIssuer(issuer);
        OAuth2TokenValidator<Jwt> audienceValidator = token -> {
            boolean validSubject;
            try {
                UUID.fromString(token.getSubject());
                validSubject = true;
            } catch (IllegalArgumentException | NullPointerException exception) {
                validSubject = false;
            }
            if (token.getExpiresAt() != null
                    && token.getExpiresAt().isAfter(Instant.now())
                    && token.getAudience().contains(audience)
                    && validSubject) {
                return OAuth2TokenValidatorResult.success();
            }
            return OAuth2TokenValidatorResult.failure(new OAuth2Error(
                    "invalid_token", "Required audience, UUID subject, or expiration is missing.", null));
        };
        decoder.setJwtValidator(token -> {
            OAuth2TokenValidatorResult base = issuerAndTime.validate(token);
            return base.hasErrors() ? base : audienceValidator.validate(token);
        });
        return decoder;
    }

    @Bean
    Converter<Jwt, AbstractAuthenticationToken> jwtAuthenticationConverter() {
        JwtGrantedAuthoritiesConverter scopes = new JwtGrantedAuthoritiesConverter();
        JwtAuthenticationConverter converter = new JwtAuthenticationConverter();
        converter.setJwtGrantedAuthoritiesConverter(jwt -> {
            Collection<GrantedAuthority> authorities = new ArrayList<>(scopes.convert(jwt));
            Object realmAccess = jwt.getClaims().get("realm_access");
            if (realmAccess instanceof Map<?, ?> claims && claims.get("roles") instanceof List<?> roles) {
                roles.stream()
                        .filter(String.class::isInstance)
                        .map(String.class::cast)
                        .filter(role -> role.equals("USER") || role.equals("ADMIN") || role.equals("ORGANIZATION") || role.equals(SERVICE)
                                || role.equals(METRICS))
                        .map(role -> new SimpleGrantedAuthority("ROLE_" + role))
                        .forEach(authorities::add);
            }
            return authorities;
        });
        return converter;
    }
}
