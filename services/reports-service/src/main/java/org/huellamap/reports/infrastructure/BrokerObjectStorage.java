package org.huellamap.reports.infrastructure;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.application.PublicPhotoAccess;
import org.huellamap.reports.application.port.ObjectStorage;
import org.huellamap.reports.application.port.StorageUnavailableException;

import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLException;
import javax.net.ssl.TrustManagerFactory;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.ByteArrayOutputStream;
import java.net.URI;
import java.net.http.HttpTimeoutException;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.time.Duration;
import java.time.Instant;
import java.util.Arrays;
import java.util.regex.Pattern;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ThreadLocalRandom;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/** Infrastructure adapter for the private Reports storage intermediary. */
public final class BrokerObjectStorage implements ObjectStorage {
    private static final Pattern KEY = Pattern.compile(
            "report-images/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}");
    private static final int MAX_IMAGE_BYTES = 5 * 1024 * 1024;
    private static final Duration REQUEST_TIMEOUT = Duration.ofSeconds(15);
    private static final int READ_ATTEMPTS = 6;
    private static final Duration READ_BUDGET = Duration.ofMillis(8500);
    private static final System.Logger LOG = System.getLogger(BrokerObjectStorage.class.getName());
    private final URI endpoint;
    private final String signingHost;
    private final Path identity;
    private final Path trust;
    private final char[] password;
    private final ObjectMapper json;

    private byte[] lastIdentity;
    private byte[] lastTrust;
    private HttpClient client;

    public BrokerObjectStorage(URI endpoint, String signingHost, Path identity, Path trust,
                               char[] password, ObjectMapper json) {
        if (!"https".equals(endpoint.getScheme()) || endpoint.getHost() == null
                || endpoint.getUserInfo() != null || endpoint.getRawQuery() != null
                || endpoint.getRawFragment() != null || !endpoint.getPath().matches("|/")) {
            throw new IllegalArgumentException("Storage intermediary requires an HTTPS origin");
        }
        if (!signingHost.matches("[a-z0-9.-]+\\.amazonaws\\.com")) {
            throw new IllegalArgumentException("Storage intermediary requires an Amazon S3 signing host");
        }
        this.endpoint = endpoint;
        this.signingHost = signingHost;
        this.identity = identity;
        this.trust = trust;
        this.password = password.clone();
        this.json = json;
    }

    @Override
    public String put(byte[] content, String contentType) {
        if (content.length < 1 || content.length > MAX_IMAGE_BYTES) {
            throw new IllegalArgumentException("Invalid storage image size");
        }
        var request = request("/objects").header("Content-Type", contentType)
                .POST(HttpRequest.BodyPublishers.ofByteArray(content)).build();
        try {
            return key(json.readValue(exchange(request, 201, 1024), StoredObject.class).key());
        } catch (IOException error) {
            throw unavailable();
        }
    }

    @Override
    public byte[] get(String key) {
        String path = "/objects/" + key(key);
        long start = System.nanoTime();
        int attempts = 0;
        while (attempts < READ_ATTEMPTS) {
            long remaining = READ_BUDGET.toNanos() - (System.nanoTime() - start);
            if (remaining < TimeUnit.MILLISECONDS.toNanos(10)) {
                break;
            }
            long attemptBudget = TimeUnit.MILLISECONDS.toNanos(attempts == 0 ? 2000 : 1250);
            var request = request(path).timeout(Duration.ofNanos(Math.min(remaining, attemptBudget))).GET().build();
            try {
                byte[] content = exchange(request, 200, MAX_IMAGE_BYTES, attempts > 0);
                if (attempts > 0) {
                    LOG.log(System.Logger.Level.INFO, "Storage read recovered on attempt {0}", attempts + 1);
                }
                return content;
            } catch (StorageUnavailableException transientError) {
                attempts++;
                long delay = ThreadLocalRandom.current().nextLong(100, 176);
                if (attempts >= READ_ATTEMPTS || READ_BUDGET.toNanos() - (System.nanoTime() - start)
                        <= TimeUnit.MILLISECONDS.toNanos(delay + 10)) {
                    break;
                }
                try {
                    Thread.sleep(delay);
                } catch (InterruptedException error) {
                    Thread.currentThread().interrupt();
                    throw unavailable();
                }
            }
        }
        LOG.log(System.Logger.Level.WARNING, "Storage read unavailable after {0} attempts in {1} ms",
                attempts, TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - start));
        throw new StorageUnavailableException();
    }

    @Override
    public PublicPhotoAccess signGet(String key, Duration duration) {
        long seconds = duration.toSeconds();
        if (seconds < 1 || seconds > 900) {
            throw new IllegalArgumentException("Invalid storage signature duration");
        }
        var request = request("/sign/" + key(key) + "?seconds=" + seconds)
                .POST(HttpRequest.BodyPublishers.noBody()).build();
        Instant latest = Instant.now().plusSeconds(seconds + 5);
        try {
            var result = json.readValue(exchange(request, 200, 8192), SignedObject.class);
            if (result.url() == null || result.expiresAt() == null
                    || !"https".equals(result.url().getScheme())
                    || !signingHost.equals(result.url().getHost())
                    || result.url().getUserInfo() != null || result.url().getPort() != -1
                    || !("/" + key).equals(result.url().getRawPath())
                    || result.url().getRawFragment() != null || result.url().getRawQuery() == null
                    || !result.expiresAt().isAfter(Instant.now()) || result.expiresAt().isAfter(latest)) {
                throw unavailable();
            }
            return new PublicPhotoAccess(result.url(), result.expiresAt());
        } catch (IOException error) {
            throw unavailable();
        }
    }

    @Override
    public void delete(String key) {
        exchange(request("/objects/" + key(key)).DELETE().build(), 204, 0);
    }

    private static String key(String key) {
        if (key == null || !KEY.matcher(key).matches()) {
            throw new IllegalArgumentException("Invalid report image storage key");
        }
        return key;
    }

    private HttpRequest.Builder request(String path) {
        return HttpRequest.newBuilder(endpoint.resolve(path)).timeout(REQUEST_TIMEOUT);
    }

    private byte[] exchange(HttpRequest request, int expectedStatus, int limit) {
        return exchange(request, expectedStatus, limit, false);
    }

    private byte[] exchange(HttpRequest request, int expectedStatus, int limit, boolean reconnect) {
        var bytes = new ByteArrayOutputStream(Math.min(limit, 8192));
        try {
            var pending = tlsClient(reconnect).sendAsync(request, HttpResponse.BodyHandlers.ofByteArrayConsumer(
                    part -> part.ifPresent(chunk -> {
                        if (chunk.length > limit - bytes.size()) {
                            throw unavailable();
                        }
                        bytes.writeBytes(chunk);
                    })));
            try {
                var response = pending.get(request.timeout().orElseThrow().toMillis(), TimeUnit.MILLISECONDS);
                if (response.statusCode() == 502 || response.statusCode() == 503 || response.statusCode() == 504) {
                    throw new StorageUnavailableException();
                }
                if (response.statusCode() != expectedStatus) {
                    throw unavailable();
                }
                return bytes.toByteArray();
            } finally {
                pending.cancel(true);
            }
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            throw unavailable();
        } catch (TimeoutException error) {
            throw new StorageUnavailableException();
        } catch (ExecutionException error) {
            if (error.getCause() instanceof HttpTimeoutException
                    || (error.getCause() instanceof IOException && !(error.getCause() instanceof SSLException))) {
                throw new StorageUnavailableException();
            }
            throw unavailable();
        } catch (IOException | GeneralSecurityException error) {
            throw unavailable();
        }
    }

    private synchronized HttpClient tlsClient(boolean reconnect) throws IOException, GeneralSecurityException {
        byte[] identityBytes = Files.readAllBytes(identity);
        byte[] trustBytes = Files.readAllBytes(trust);
        if (!reconnect && client != null && Arrays.equals(lastIdentity, identityBytes)
                && Arrays.equals(lastTrust, trustBytes)) {
            return client;
        }
        var keyManagers = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        keyManagers.init(store(identityBytes), password);
        var trustManagers = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        trustManagers.init(store(trustBytes));
        var tls = SSLContext.getInstance("TLS");
        tls.init(keyManagers.getKeyManagers(), trustManagers.getTrustManagers(), null);
        var replacement = HttpClient.newBuilder().sslContext(tls)
                .connectTimeout(Duration.ofSeconds(4))
                .followRedirects(HttpClient.Redirect.NEVER).build();
        client = replacement;
        lastIdentity = identityBytes;
        lastTrust = trustBytes;
        return replacement;
    }

    private KeyStore store(byte[] content) throws IOException, GeneralSecurityException {
        var result = KeyStore.getInstance("PKCS12");
        result.load(new ByteArrayInputStream(content), password);
        return result;
    }

    private static IllegalStateException unavailable() {
        // Do not propagate response bodies, signed links or TLS material into logs.
        return new IllegalStateException("Reports storage intermediary request failed");
    }

    private record StoredObject(String key) { }
    private record SignedObject(URI url, Instant expiresAt) { }
}
