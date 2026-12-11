import java.io.InputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.Arrays;
import java.util.Base64;
import java.util.regex.Pattern;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManagerFactory;
import org.huellamap.reports.application.PublicPhotoAccess;
import org.huellamap.reports.application.port.ObjectStorage;

/** Synthetic contract probe only. No application wiring or AWS provider. */
public final class StoragePortProbe implements ObjectStorage {
    private final URI endpoint;
    private final HttpClient client;

    private StoragePortProbe(URI endpoint, SSLContext tls) {
        this.endpoint = endpoint;
        this.client = HttpClient.newBuilder()
            .sslContext(tls).connectTimeout(Duration.ofSeconds(4)).build();
    }

    private byte[] request(String method, String path, byte[] body, int status) {
        try {
            var request = HttpRequest.newBuilder(endpoint.resolve(path))
                .timeout(Duration.ofSeconds(12)).header("Content-Type", "image/png")
                .method(method, HttpRequest.BodyPublishers.ofByteArray(body)).build();
            var response = client.send(request, HttpResponse.BodyHandlers.ofByteArray());
            if (response.statusCode() != status) {
                throw new IllegalStateException("Unexpected broker HTTP status " + response.statusCode());
            }
            return response.body();
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("Broker call interrupted");
        } catch (java.io.IOException error) {
            throw new IllegalStateException("Broker transport failed");
        }
    }

    private static String field(byte[] body, String key) {
        var matcher = Pattern.compile("\"" + key + "\"\\s*:\\s*\"([^\"]+)\"")
            .matcher(new String(body, java.nio.charset.StandardCharsets.UTF_8));
        if (!matcher.find()) throw new IllegalStateException("Broker response field missing");
        return matcher.group(1);
    }

    @Override public String put(byte[] content, String type) {
        if (!"image/png".equals(type)) throw new IllegalArgumentException("Synthetic PNG required");
        return field(request("POST", "/objects", content, 201), "key");
    }

    @Override public byte[] get(String key) {
        return request("GET", "/objects/" + key, new byte[0], 200);
    }

    @Override public PublicPhotoAccess signGet(String key, Duration duration) {
        URI url = URI.create(field(request("POST", "/presign/" + key + "?ttl="
            + duration.toSeconds(), new byte[0], 200), "url"));
        var date = Pattern.compile("(?:^|&)X-Amz-Date=([0-9]{8}T[0-9]{6}Z)")
            .matcher(url.getRawQuery());
        if (!date.find()) throw new IllegalStateException("Signature timestamp missing");
        Instant signed = LocalDateTime.parse(date.group(1),
            DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss'Z'")).toInstant(ZoneOffset.UTC);
        return new PublicPhotoAccess(url, signed.plus(duration));
    }

    @Override public void delete(String key) {
        request("DELETE", "/objects/" + key, new byte[0], 204);
    }

    private static KeyStore store(String path, char[] password) throws Exception {
        var result = KeyStore.getInstance("PKCS12");
        try (InputStream stream = Files.newInputStream(Path.of(path))) {
            result.load(stream, password);
        }
        return result;
    }

    public static void main(String[] args) throws Exception {
        char[] password = "synthetic-only".toCharArray();
        var km = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        km.init(store(args[1], password), password);
        var tm = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        tm.init(store(args[2], password));
        var context = SSLContext.getInstance("TLS");
        context.init(km.getKeyManagers(), tm.getTrustManagers(), null);
        ObjectStorage storage = new StoragePortProbe(URI.create(args[0]), context);
        byte[] image = Base64.getDecoder().decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j1ioAAAAASUVORK5CYII=");
        String key = storage.put(image, "image/png");
        try {
            if (!Arrays.equals(image, storage.get(key))) throw new AssertionError("Payload differs");
            var signed = storage.signGet(key, Duration.ofSeconds(60));
            var fetched = HttpClient.newHttpClient().send(
                HttpRequest.newBuilder(signed.url()).timeout(Duration.ofSeconds(8)).GET().build(),
                HttpResponse.BodyHandlers.ofByteArray());
            if (fetched.statusCode() != 200 || !Arrays.equals(image, fetched.body())
                    || !signed.expiresAt().isAfter(Instant.now())) {
                throw new AssertionError("Signed download validation failed");
            }
        } finally {
            storage.delete(key);
        }
        System.out.println("JAVA ObjectStorage: put, get, signGet, delete through mTLS; signed read matched");
    }
}
