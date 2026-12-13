package org.huellamap.reports.infrastructure;

import org.junit.jupiter.api.Test;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import software.amazon.awssdk.auth.credentials.AwsBasicCredentials;
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.s3.S3Client;
import software.amazon.awssdk.services.s3.S3Configuration;
import software.amazon.awssdk.services.s3.model.ServerSideEncryption;
import software.amazon.awssdk.services.s3.presigner.S3Presigner;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

@Testcontainers
class SeaweedPhotoSigningTest {
    @Container
    static final GenericContainer<?> S3 = new GenericContainer<>("chrislusf/seaweedfs:4.22")
            .withEnv("AWS_ACCESS_KEY_ID", "storage-test")
            .withEnv("AWS_SECRET_ACCESS_KEY", "disposable-storage-test-only")
            .withEnv("WEED_S3_SSE_KEK", "0123456789abcdef".repeat(4))
            .withExposedPorts(5000)
            .withCommand("mini", "-dir=/data", "-s3.port=5000");

    @Test
    void servesOnlyValidSignaturesAndRejectsExpiredTamperedAndUnsignedRequests() throws Exception {
        var endpoint = URI.create("http://" + S3.getHost() + ":" + S3.getMappedPort(5000));
        var credentials = StaticCredentialsProvider.create(
                AwsBasicCredentials.create("storage-test", "disposable-storage-test-only"));
        var config = S3Configuration.builder().pathStyleAccessEnabled(true).chunkedEncodingEnabled(false).build();
        try (var client = S3Client.builder().endpointOverride(endpoint).region(Region.US_EAST_1)
                    .credentialsProvider(credentials).serviceConfiguration(config).build();
             var presigner = S3Presigner.builder().endpointOverride(endpoint).region(Region.US_EAST_1)
                    .credentialsProvider(credentials).serviceConfiguration(config).build();
             var http = HttpClient.newHttpClient()) {
            String bucket = "reports-test-private";
            client.createBucket(request -> request.bucket(bucket));
            var storage = new S3ObjectStorage(client, presigner, bucket);
            byte[] png = Base64.getDecoder().decode(
                    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGOoBwAAgQCA05RTSgAAAABJRU5ErkJggg==");
            String key = storage.put(png, "image/png");
            assertEquals(ServerSideEncryption.AES256,
                    client.headObject(request -> request.bucket(bucket).key(key)).serverSideEncryption());

            var access = storage.signGet(key, Duration.ofSeconds(5));
            var valid = fetch(http, access.url());
            assertEquals(200, valid.statusCode());
            assertEquals("image/png", valid.headers().firstValue("Content-Type").orElseThrow());
            assertArrayEquals(png, valid.body());
            String tampered = access.url().toASCIIString()
                    .replaceFirst("X-Amz-Signature=[0-9a-f]+", "X-Amz-Signature=" + "0".repeat(64));
            assertEquals(403, fetch(http, URI.create(tampered)).statusCode());
            URI unsigned = URI.create(endpoint + access.url().getRawPath());
            assertEquals(403, fetch(http, unsigned).statusCode());

            Instant afterExpiry = access.expiresAt().plusSeconds(2);
            Duration remaining = Duration.between(Instant.now(), afterExpiry);
            if (!remaining.isNegative()) {
                Thread.sleep(remaining);
            }
            var expired = fetch(http, access.url());
            assertEquals(403, expired.statusCode());
            assertTrue(new String(expired.body(), java.nio.charset.StandardCharsets.UTF_8)
                    .toLowerCase(java.util.Locale.ROOT).contains("expir"), "Expected storage expiry error");
        }
    }

    private static HttpResponse<byte[]> fetch(HttpClient http, URI uri) throws InterruptedException {
        try {
            return http.send(HttpRequest.newBuilder(uri).timeout(Duration.ofSeconds(10)).GET().build(),
                    HttpResponse.BodyHandlers.ofByteArray());
        } catch (java.io.IOException failure) {
            throw new AssertionError("Storage request failed (" + failure.getClass().getSimpleName() + ")");
        }
    }
}
