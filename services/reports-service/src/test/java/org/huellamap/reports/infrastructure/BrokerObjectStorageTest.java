package org.huellamap.reports.infrastructure;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpsConfigurator;
import com.sun.net.httpserver.HttpsServer;
import org.huellamap.reports.application.port.ObjectStorage;
import org.huellamap.reports.application.port.StorageUnavailableException;
import org.huellamap.reports.config.BrokerStorageConfig;
import org.huellamap.reports.config.StorageConfig;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import software.amazon.awssdk.services.s3.S3Client;
import software.amazon.awssdk.services.s3.presigner.S3Presigner;

import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.file.Files;
import java.security.KeyStore;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.nio.file.Path;
import java.time.Duration;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatIllegalArgumentException;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class BrokerObjectStorageTest {
    @Test
    void brokerModeDoesNotCreateAwsClients() {
        new ApplicationContextRunner()
                .withBean(ObjectMapper.class, ObjectMapper::new)
                .withUserConfiguration(BrokerStorageConfig.class, StorageConfig.class, S3ObjectStorage.class)
                .withPropertyValues(
                        "huellamap.storage.provider=broker",
                        "REPORTS_STORAGE_BROKER_ORIGIN=https://storage.example:8443",
                        "REPORTS_STORAGE_BROKER_SIGNING_HOST=isolated.s3.us-east-1.amazonaws.com",
                        "REPORTS_STORAGE_BROKER_IDENTITY=client.p12",
                        "REPORTS_STORAGE_BROKER_TRUST=trust.p12",
                        "REPORTS_STORAGE_BROKER_STORE_PASSWORD=fixture")
                .run(context -> {
                    assertThat(context).hasSingleBean(ObjectStorage.class);
                    assertThat(context.getBean(ObjectStorage.class)).isInstanceOf(BrokerObjectStorage.class);
                    assertThat(context).doesNotHaveBean(S3Client.class).doesNotHaveBean(S3Presigner.class);
                });
    }

    @Test
    void validatesInputsBeforeOpeningAnyConnection() {
        assertThatIllegalArgumentException().isThrownBy(() -> storage("http://storage.example:8443"));
        ObjectStorage storage = storage("https://storage.example:8443");
        String key = "report-images/0be76eee-2d75-4c2d-a740-5836dc18c505";
        assertThatIllegalArgumentException().isThrownBy(() -> storage.get("report-images/../outside"));
        assertThatIllegalArgumentException().isThrownBy(() -> storage.delete("https://elsewhere.example/image"));
        assertThatIllegalArgumentException().isThrownBy(() -> storage.signGet(key, Duration.ofSeconds(901)));
        assertThatIllegalArgumentException().isThrownBy(() -> storage.put(new byte[0], "image/png"));
    }

    @Test
    void retriesOneReadOverTlsWithoutRetryingUploads(@TempDir Path temporary) throws Exception {
        Path identity = temporary.resolve("identity.p12");
        Path trust = temporary.resolve("trust.p12");
        char[] password = "fixture-password".toCharArray();
        String keytool = Path.of(System.getProperty("java.home"), "bin", "keytool").toString();
        var generator = new ProcessBuilder(keytool, "-genkeypair", "-alias", "fixture", "-keyalg", "RSA",
                "-dname", "CN=localhost", "-ext", "SAN=dns:localhost", "-validity", "1",
                "-storetype", "PKCS12", "-storepass", new String(password), "-keystore", identity.toString())
                .redirectErrorStream(true).redirectOutput(temporary.resolve("keytool.log").toFile()).start();
        assertThat(generator.waitFor(20, TimeUnit.SECONDS)).isTrue();
        assertThat(generator.exitValue()).isZero();

        var serverStore = KeyStore.getInstance("PKCS12");
        try (var input = Files.newInputStream(identity)) {
            serverStore.load(input, password);
        }
        var trustStore = KeyStore.getInstance("PKCS12");
        trustStore.load(null, password);
        trustStore.setCertificateEntry("fixture", serverStore.getCertificate("fixture"));
        try (var output = Files.newOutputStream(trust)) {
            trustStore.store(output, password);
        }
        var keys = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        keys.init(serverStore, password);
        SSLContext tls = SSLContext.getInstance("TLS");
        tls.init(keys.getKeyManagers(), null, null);

        var reads = new AtomicInteger();
        var writes = new AtomicInteger();
        byte[] content = {1, 2, 3};
        var server = HttpsServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.setHttpsConfigurator(new HttpsConfigurator(tls));
        server.createContext("/objects", exchange -> {
            try (exchange) {
                if ("GET".equals(exchange.getRequestMethod()) && reads.incrementAndGet() == 2) {
                    exchange.sendResponseHeaders(200, content.length);
                    exchange.getResponseBody().write(content);
                } else {
                    if ("POST".equals(exchange.getRequestMethod())) {
                        writes.incrementAndGet();
                        exchange.getRequestBody().readAllBytes();
                    }
                    exchange.sendResponseHeaders(503, -1);
                }
            }
        });
        server.start();
        try {
            ObjectStorage storage = new BrokerObjectStorage(
                    URI.create("https://localhost:" + server.getAddress().getPort()),
                    "isolated.s3.us-east-1.amazonaws.com", identity, trust, password, new ObjectMapper());
            assertThat(storage.get("report-images/0be76eee-2d75-4c2d-a740-5836dc18c505")).isEqualTo(content);
            assertThat(reads.get()).isEqualTo(2);
            assertThatThrownBy(() -> storage.put(content, "image/png")).isInstanceOf(StorageUnavailableException.class);
            assertThat(writes.get()).isEqualTo(1);
        } finally {
            server.stop(0);
        }
    }

    private BrokerObjectStorage storage(String endpoint) {
        return new BrokerObjectStorage(URI.create(endpoint), "isolated.s3.us-east-1.amazonaws.com",
                Path.of("client.p12"), Path.of("trust.p12"), "fixture".toCharArray(), new ObjectMapper());
    }
}
