package org.huellamap.reports.infrastructure;

import org.junit.jupiter.api.Test;
import org.huellamap.reports.application.port.ObjectStorage;
import static org.mockito.Mockito.mock;
import software.amazon.awssdk.services.s3.presigner.S3Presigner;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.utility.DockerImageName;
import software.amazon.awssdk.auth.credentials.AwsBasicCredentials;
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.s3.S3Client;
import software.amazon.awssdk.services.s3.S3Configuration;
import software.amazon.awssdk.services.s3.model.CreateBucketRequest;

import java.net.URI;
import java.nio.charset.StandardCharsets;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;

@Testcontainers
class S3ObjectStorageTest {
    private static final String BUCKET = "reports-test-private";

    @Container
    static final GenericContainer<?> S3 = new GenericContainer<>(DockerImageName.parse("motoserver/moto:5.0.28"))
            .withExposedPorts(5000)
            .withCommand("-H", "0.0.0.0", "-p", "5000");

    @Test
    void storesRetrievesAndDeletesAnObjectUsingTheS3Api() {
        try (S3Client client = S3Client.builder()
                .endpointOverride(URI.create("http://" + S3.getHost() + ":" + S3.getMappedPort(5000)))
                .region(Region.US_EAST_1)
                .credentialsProvider(StaticCredentialsProvider.create(AwsBasicCredentials.create("test", "test")))
                .serviceConfiguration(S3Configuration.builder()
                        .pathStyleAccessEnabled(true)
                        .chunkedEncodingEnabled(false)
                        .build())
                .build()) {
            client.createBucket(CreateBucketRequest.builder().bucket(BUCKET).build());
            ObjectStorage storage = new S3ObjectStorage(client, mock(S3Presigner.class), BUCKET);
            byte[] content = "private-image".getBytes(StandardCharsets.UTF_8);

            String key = storage.put(content, "image/png");

            byte[] downloaded = storage.get(key);
            assertArrayEquals(content, downloaded, new String(downloaded, StandardCharsets.UTF_8));
            storage.delete(key);
        }
    }
}
