package org.huellamap.reports.config;

import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.RSASSASigner;
import com.nimbusds.jose.jwk.JWKSet;
import com.nimbusds.jose.jwk.RSAKey;
import com.nimbusds.jose.jwk.gen.RSAKeyGenerator;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtException;
import org.springframework.security.oauth2.jwt.JwtDecoder;

import com.sun.net.httpserver.HttpServer;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.Date;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class SecurityConfigTest {
    private static final String AUDIENCE = "reports-service";
    private RSAKey signingKey;
    private HttpServer jwksServer;
    private String issuer;

    @BeforeEach
    void startJwksServer() throws Exception {
        signingKey = new RSAKeyGenerator(2048).keyID("reports-test-key").generate();
        jwksServer = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        issuer = "http://127.0.0.1:" + jwksServer.getAddress().getPort() + "/auth/realms/huellamap";
        byte[] jwks = new JWKSet(signingKey.toPublicJWK()).toString().getBytes(StandardCharsets.UTF_8);
        jwksServer.createContext("/auth/realms/huellamap/protocol/openid-connect/certs", exchange -> {
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, jwks.length);
            exchange.getResponseBody().write(jwks);
            exchange.close();
        });
        jwksServer.start();
    }

    @AfterEach
    void stopJwksServer() {
        if (jwksServer != null) jwksServer.stop(0);
    }

    @Test
    void acceptsValidSignatureIssuerAudienceUuidSubjectAndExpiration() throws Exception {
        JwtDecoder decoder = new SecurityConfig().jwtDecoder(issuer, "", AUDIENCE);

        Jwt decoded = decoder.decode(token(issuer, UUID.randomUUID().toString(), AUDIENCE, Instant.now().plusSeconds(120)));

        assertEquals(issuer, decoded.getIssuer().toString());
    }

    @Test
    void rejectsWrongIssuerAudienceNonUuidSubjectMissingExpiryAndInvalidSignature() throws Exception {
        JwtDecoder decoder = new SecurityConfig().jwtDecoder(issuer, "", AUDIENCE);

        assertThrows(JwtException.class, () -> decoder.decode(token(issuer + "/wrong", UUID.randomUUID().toString(),
                AUDIENCE, Instant.now().plusSeconds(60))));
        assertThrows(JwtException.class, () -> decoder.decode(token(issuer, UUID.randomUUID().toString(),
                "other-service", Instant.now().plusSeconds(60))));
        assertThrows(JwtException.class, () -> decoder.decode(token(issuer, "username", AUDIENCE,
                Instant.now().plusSeconds(60))));
        assertThrows(JwtException.class, () -> decoder.decode(token(issuer, UUID.randomUUID().toString(),
                AUDIENCE, null)));

        String signed = token(issuer, UUID.randomUUID().toString(), AUDIENCE, Instant.now().plusSeconds(60));
        String tampered = signed.substring(0, signed.lastIndexOf('.') + 1) + "invalid";
        assertThrows(JwtException.class, () -> decoder.decode(tampered));
    }

    @Test
    void rejectsAnExpiredAccessTokenWithinTheDefaultJwtClockSkew() throws Exception {
        JwtDecoder decoder = new SecurityConfig().jwtDecoder(issuer, "", AUDIENCE);
        assertThrows(JwtException.class, () -> decoder.decode(token(issuer, UUID.randomUUID().toString(),
                AUDIENCE, Instant.now().minusSeconds(1))));
    }

    @Test
    void mapsOnlyHuellaMapRealmRolesToAuthorities() {
        Instant now = Instant.now();
        Jwt jwt = Jwt.withTokenValue("test")
                .header("alg", "RS256")
                .subject(UUID.randomUUID().toString())
                .issuedAt(now)
                .expiresAt(now.plusSeconds(60))
                .claim("realm_access", Map.of("roles", List.of("USER", "ADMIN", "ORGANIZATION", "UNRECOGNIZED")))
                .build();

        var authentication = new SecurityConfig().jwtAuthenticationConverter().convert(jwt);

        assertEquals(3, authentication.getAuthorities().size());
        assertEquals(List.of("ROLE_ADMIN", "ROLE_ORGANIZATION", "ROLE_USER"), authentication.getAuthorities().stream()
                .map(authority -> authority.getAuthority())
                .sorted()
                .toList());
    }

    private String token(String tokenIssuer, String subject, String audience, Instant expiresAt) throws Exception {
        JWTClaimsSet.Builder claims = new JWTClaimsSet.Builder()
                .issuer(tokenIssuer)
                .subject(subject)
                .audience(audience)
                .issueTime(Date.from(Instant.now().minusSeconds(10)));
        if (expiresAt != null) claims.expirationTime(Date.from(expiresAt));
        SignedJWT jwt = new SignedJWT(
                new JWSHeader.Builder(JWSAlgorithm.RS256).keyID(signingKey.getKeyID()).build(),
                claims.build());
        jwt.sign(new RSASSASigner(signingKey));
        return jwt.serialize();
    }
}
