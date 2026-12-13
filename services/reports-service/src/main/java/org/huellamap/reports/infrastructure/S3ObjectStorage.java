package org.huellamap.reports.infrastructure;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.huellamap.reports.application.PublicPhotoAccess;
import org.huellamap.reports.application.port.ObjectStorage;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import software.amazon.awssdk.core.ResponseBytes;
import software.amazon.awssdk.core.sync.RequestBody;
import software.amazon.awssdk.services.s3.S3Client;
import software.amazon.awssdk.services.s3.model.DeleteObjectRequest;
import software.amazon.awssdk.services.s3.model.GetObjectRequest;
import software.amazon.awssdk.services.s3.model.GetObjectResponse;
import software.amazon.awssdk.services.s3.model.PutObjectRequest;
import software.amazon.awssdk.services.s3.model.ServerSideEncryption;

import software.amazon.awssdk.services.s3.presigner.S3Presigner;

import java.net.URI;
import java.time.Duration;
import java.util.UUID;

@Component
@ConditionalOnProperty(name = "huellamap.storage.provider", havingValue = "direct", matchIfMissing = true)
public class S3ObjectStorage implements ObjectStorage {
    private final S3Client s3;
    private final S3Presigner presigner;
    private final String bucket;

    public S3ObjectStorage(S3Client s3, S3Presigner presigner, @Value("${huellamap.storage.bucket}") String bucket) {
        this.s3 = s3;
        this.presigner = presigner;
        this.bucket = bucket;
    }

    @Override
    public String put(byte[] content, String contentType) {
        String key = "report-images/" + UUID.randomUUID();
        s3.putObject(PutObjectRequest.builder()
                        .bucket(bucket)
                        .key(key)
                        .contentType(contentType)
                        .serverSideEncryption(ServerSideEncryption.AES256)
                        .build(),
                RequestBody.fromBytes(content));
        return key;
    }

    @Override
    public byte[] get(String key) {
        ResponseBytes<GetObjectResponse> response = s3.getObjectAsBytes(
                GetObjectRequest.builder().bucket(bucket).key(key).build());
        return response.asByteArray();
    }

    @Override
    public PublicPhotoAccess signGet(String key, Duration duration) {
        var signed = presigner.presignGetObject(request -> request.signatureDuration(duration)
                .getObjectRequest(object -> object.bucket(bucket).key(key)
                        .responseCacheControl("private, no-store")));
        return new PublicPhotoAccess(URI.create(signed.url().toExternalForm()), signed.expiration());
    }

    @Override
    public void delete(String key) {
        s3.deleteObject(DeleteObjectRequest.builder().bucket(bucket).key(key).build());
    }
}
