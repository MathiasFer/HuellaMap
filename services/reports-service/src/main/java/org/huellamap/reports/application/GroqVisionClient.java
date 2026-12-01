package org.huellamap.reports.application;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.api.ImageAnalysisResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.server.ResponseStatusException;

import java.util.List;
import java.util.Map;

import static org.springframework.http.HttpStatus.SERVICE_UNAVAILABLE;

@Component
public class GroqVisionClient {
    private static final String SYSTEM_PROMPT = """
            Describe only visible animal attributes. Never infer identity, ownership, emotions, or medical status.
            Return only JSON with species (DOG, CAT, OTHER, UNKNOWN), ageRange, size, sex
            (MALE, FEMALE, UNKNOWN), colors (array), description (short factual text), and confidence (0 to 1).
            Do not include names, location, or other personal data. These are suggestions and must be reviewed by a person.
            """;

    private final RestClient restClient;
    private final ObjectMapper objectMapper;
    private final boolean enabled;
    private final String apiKey;
    private final String model;

    public GroqVisionClient(
            RestClient groqRestClient,
            ObjectMapper objectMapper,
            @Value("${huellamap.ai.groq.enabled:false}") boolean enabled,
            @Value("${huellamap.ai.groq.api-key:}") String apiKey,
            @Value("${huellamap.ai.groq.model:qwen/qwen3.8-27b}") String model) {
        this.restClient = groqRestClient;
        this.objectMapper = objectMapper;
        this.enabled = enabled;
        this.apiKey = apiKey;
        this.model = model;
    }

    @SuppressWarnings("unchecked")
    public ImageAnalysisResponse analyze(SanitizedImage image) {
        if (!enabled || apiKey == null || apiKey.isBlank()) {
            throw new ResponseStatusException(SERVICE_UNAVAILABLE, "Image analysis is not configured.");
        }
        String imageUrl = "data:" + image.contentType() + ";base64,"
                + java.util.Base64.getEncoder().encodeToString(image.content());
        Map<String, Object> request = Map.of(
                "model", model,
                "temperature", 0,
                "max_tokens", 500,
                "response_format", Map.of("type", "json_object"),
                "messages", List.of(
                        Map.of("role", "system", "content", SYSTEM_PROMPT),
                        Map.of("role", "user", "content", List.of(
                                Map.of("type", "text", "text", "Suggest a factual description for this animal photo."),
                                Map.of("type", "image_url", "image_url", Map.of("url", imageUrl))))));
        Map response = restClient.post()
                .uri("/chat/completions")
                .contentType(MediaType.APPLICATION_JSON)
                .body(request)
                .retrieve()
                .body(Map.class);
        try {
            Object choicesObject = response == null ? null : response.get("choices");
            if (!(choicesObject instanceof List<?> choices) || choices.isEmpty()
                    || !(choices.getFirst() instanceof Map<?, ?> choice)
                    || !(choice.get("message") instanceof Map<?, ?> message)
                    || !(message.get("content") instanceof String content)) {
                throw new IllegalStateException("The vision provider returned an unsupported response.");
            }
            Map<String, Object> suggestion = objectMapper.readValue(content, Map.class);
            double confidence = number(suggestion.get("confidence"));
            return new ImageAnalysisResponse(
                    text(suggestion.get("species"), "UNKNOWN"),
                    text(suggestion.get("ageRange"), "UNKNOWN"),
                    text(suggestion.get("size"), "UNKNOWN"),
                    text(suggestion.get("sex"), "UNKNOWN"),
                    strings(suggestion.get("colors")),
                    text(suggestion.get("description"), "No description suggested."),
                    Math.clamp(confidence, 0, 1),
                    true);
        } catch (JsonProcessingException | ClassCastException exception) {
            throw new IllegalStateException("The vision provider returned invalid structured data.", exception);
        }
    }

    private static String text(Object value, String fallback) {
        return value instanceof String text && !text.isBlank() ? text.substring(0, Math.min(2000, text.length())) : fallback;
    }

    private static double number(Object value) {
        return value instanceof Number number ? number.doubleValue() : 0;
    }

    private static List<String> strings(Object value) {
        if (!(value instanceof List<?> values)) return List.of();
        return values.stream()
                .filter(String.class::isInstance)
                .map(String.class::cast)
                .limit(5)
                .map(color -> color.substring(0, Math.min(32, color.length())))
                .toList();
    }
}
