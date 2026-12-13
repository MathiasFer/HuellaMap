package org.huellamap.reports.infrastructure;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import org.huellamap.reports.application.SanitizedImage;
import org.huellamap.reports.application.port.ImageAnalysisFailure;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpConnectTimeoutException;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Consumer;

import static org.huellamap.reports.application.port.ImageAnalysisFailure.Kind.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

class GroqVisionClientTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String MODEL = "qwen/qwen3.8-27b";
    private static final Duration REQUEST_TIMEOUT = Duration.ofSeconds(3);
    private static final SanitizedImage IMAGE = new SanitizedImage(new byte[]{1, 2, 3}, "image/jpeg", 1, 1);
    private static final String DOG = """
            {"animalPresent":true,"species":"DOG","ageRange":null,"breed":"Labrador retriever","size":"Mediano","sex":"UNKNOWN",
             "colors":["café"],"description":"Perro de pelaje corto y café.","confidence":0.91}
            """;

    @Test
    void sendsSanitizedBytesAndStrictSchemaAndReturnsSpanishSuggestions() throws Exception {
        var sent = new AtomicReference<com.fasterxml.jackson.databind.JsonNode>();
        withServer(exchange -> {
            assertEquals("POST", exchange.getRequestMethod());
            assertTrue("Bearer stub-only".equals(exchange.getRequestHeaders().getFirst("Authorization")));
            try {
                sent.set(JSON.readTree(exchange.getRequestBody()));
            } catch (IOException failure) {
                throw new IllegalStateException(failure);
            }
            reply(exchange, 200, envelope(DOG));
        }, client -> {
            var result = client.analyze(IMAGE, REQUEST_TIMEOUT);
            assertEquals("DOG", result.species());
            assertEquals("Labrador retriever", result.breed());
            assertEquals("Perro de pelaje corto y café.", result.description());
            assertEquals(List.of("café"), result.colors());
            assertNull(result.ageRange());
            assertTrue(result.animalPresent() && result.humanReviewRequired());
            var request = sent.get();
            assertEquals(MODEL, request.path("model").asText());
            assertEquals("none", request.path("reasoning_effort").asText());
            assertTrue(request.at("/response_format/json_schema/strict").asBoolean());
            assertEquals("data:image/jpeg;base64,AQID", request.at("/messages/1/content/1/image_url/url").asText());
        });
    }

    @Test
    void returnsNoSuggestionsForPhotosWithoutAnAnimal() throws Exception {
        String noAnimal = """
                {"animalPresent":false,"species":"UNKNOWN","ageRange":null,"breed":null,"size":null,"sex":"UNKNOWN",
                 "colors":[],"description":null,"confidence":0}
                """;
        withServer(exchange -> reply(exchange, 200, envelope(noAnimal)), client -> {
            var result = client.analyze(IMAGE, REQUEST_TIMEOUT);
            assertFalse(result.animalPresent());
            assertNull(result.breed());
            assertEquals(List.of(), result.colors());
            assertNull(result.description());
        });
    }

    @ParameterizedTest
    @CsvSource(value = {
            "CAT|Siamés|Siamés",
            "DOG|Mestizo|Mestizo",
            "DOG|Sin identificar|NULL",
            "OTHER|Holstein|Holstein",
            "OTHER|NULL|NULL"
    }, delimiter = '|', nullValues = "NULL")
    void normalizesOnlyUnsupportedOrUnknownBreedSuggestions(String species, String input, String expected)
            throws Exception {
        String output = DOG.replace("\"DOG\"", "\"" + species + "\"")
                .replace("\"Labrador retriever\"", JSON.writeValueAsString(input));
        withServer(exchange -> reply(exchange, 200, envelope(output)), client ->
                assertEquals(expected, client.analyze(IMAGE, REQUEST_TIMEOUT).breed()));
    }

    @ParameterizedTest
    @ValueSource(strings = {"malformed", "species", "confidence", "private-data", "missing-field", "trailing-json"})
    void rejectsInvalidOutput(String variant) throws Exception {
        String output = switch (variant) {
            case "malformed" -> "{";
            case "species" -> DOG.replace("DOG", "WOLF");
            case "confidence" -> DOG.replace("0.91", "9");
            case "private-data" -> DOG.replace("Perro de pelaje corto y café.", "person@example.invalid");
            case "missing-field" -> DOG.replace("\"ageRange\":null,", "");
            case "trailing-json" -> DOG + "{}";
            default -> throw new AssertionError(variant);
        };
        withServer(exchange -> reply(exchange, 200, envelope(output)), client ->
                assertEquals(INVALID_RESPONSE, assertThrows(ImageAnalysisFailure.class,
                        () -> client.analyze(IMAGE, REQUEST_TIMEOUT)).kind()));
    }

    @ParameterizedTest
    @CsvSource({"401,REJECTED", "403,REJECTED", "400,REJECTED", "429,THROTTLED",
            "500,TRANSIENT", "502,TRANSIENT", "503,TRANSIENT", "504,TRANSIENT"})
    void classifiesSafeFailuresAndRetryAfter(int status, ImageAnalysisFailure.Kind expected) throws Exception {
        withServer(exchange -> {
            if (status == 429) exchange.getResponseHeaders().add("Retry-After", "2");
            reply(exchange, status, "Technical error from stub");
        }, client -> {
            var failure = assertThrows(ImageAnalysisFailure.class, () -> client.analyze(IMAGE, REQUEST_TIMEOUT));
            assertEquals(expected, failure.kind());
            assertFalse(failure.getMessage().contains("Technical error from stub"));
            assertEquals(status == 429 ? Duration.ofSeconds(2) : null, failure.retryAfter());
        });
    }

    @Test
    void cancelsAnExchangeWhenTheResponseBodyStalls() throws Exception {
        withServer(exchange -> {
            try (exchange) {
                exchange.sendResponseHeaders(200, 0);
                exchange.getResponseBody().write('{');
                exchange.getResponseBody().flush();
                Thread.sleep(Duration.ofSeconds(3));
            } catch (IOException ignored) {
                // The client can close a timed-out exchange.
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            }
        }, client -> {
            long before = System.nanoTime();
            assertEquals(ImageAnalysisFailure.Kind.TIMEOUT, assertThrows(ImageAnalysisFailure.class,
                    () -> client.analyze(IMAGE, Duration.ofMillis(250))).kind());
            assertTrue(Duration.ofNanos(System.nanoTime() - before).compareTo(Duration.ofSeconds(2)) < 0);
        });
    }

    @Test
    void translatesAConnectTimeout() {
        HttpClient client = mock(HttpClient.class);
        when(client.sendAsync(any(HttpRequest.class), org.mockito.ArgumentMatchers.<HttpResponse.BodyHandler<byte[]>>any()))
                .thenReturn(CompletableFuture.failedFuture(new HttpConnectTimeoutException("stub connect timeout")));
        var adapter = new GroqVisionClient(client, JSON, URI.create("http://127.0.0.1:1"),
                true, "stub-only", MODEL);
        assertEquals(ImageAnalysisFailure.Kind.TIMEOUT,
                assertThrows(ImageAnalysisFailure.class, () -> adapter.analyze(IMAGE, REQUEST_TIMEOUT)).kind());
    }

    private static void withServer(Consumer<HttpExchange> handler, Consumer<GroqVisionClient> test) throws IOException {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        var workers = Executors.newVirtualThreadPerTaskExecutor();
        server.setExecutor(workers);
        server.createContext("/chat/completions", handler::accept);
        server.start();
        try (HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofMillis(500)).build()) {
            var endpoint = URI.create("http://127.0.0.1:" + server.getAddress().getPort() + "/chat/completions");
            test.accept(new GroqVisionClient(http, JSON, endpoint, true, "stub-only", MODEL));
        } finally {
            server.stop(0);
            workers.shutdownNow();
        }
    }

    private static String envelope(String content) {
        try {
            return JSON.writeValueAsString(Map.of("choices", List.of(Map.of("finish_reason", "stop",
                    "message", Map.of("content", content)))));
        } catch (IOException failure) {
            throw new IllegalStateException(failure);
        }
    }

    private static void reply(HttpExchange exchange, int status, String body) {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        try (exchange) {
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(status, bytes.length);
            exchange.getResponseBody().write(bytes);
        } catch (IOException failure) {
            throw new IllegalStateException(failure);
        }
    }
}
