package org.huellamap.reports.application;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestClient;
import org.springframework.web.server.ResponseStatusException;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.content;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.method;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;
import static org.springframework.http.HttpMethod.POST;

class GroqVisionClientTest {
    @Test
    void sendsOnlySanitizedImageDataAndReturnsHumanReviewSuggestions() {
        RestClient.Builder builder = RestClient.builder()
                .baseUrl("https://api.groq.com/openai/v1")
                .defaultHeader("Authorization", "Bearer test-groq-key");
        MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
        server.expect(requestTo("https://api.groq.com/openai/v1/chat/completions"))
                .andExpect(method(POST))
                .andExpect(header("Authorization", "Bearer test-groq-key"))
                .andExpect(content().string(org.hamcrest.Matchers.containsString("data:image/jpeg;base64,c2FmZQ==")))
                .andRespond(withSuccess("""
                        {"choices":[{"message":{"content":"{\\"species\\":\\"DOG\\",\\"ageRange\\":\\"Adult\\",\\"size\\":\\"Small\\",\\"sex\\":\\"UNKNOWN\\",\\"colors\\":[\\"brown\\"],\\"description\\":\\"Brown dog\\",\\"confidence\\":0.91}"}}]}
                        """, MediaType.APPLICATION_JSON));
        GroqVisionClient client = new GroqVisionClient(
                builder.build(), new ObjectMapper(), true, "test-groq-key", "qwen/qwen3.8-27b");

        var result = client.analyze(new SanitizedImage("safe".getBytes(), "image/jpeg", 1, 1));

        assertEquals("DOG", result.species());
        assertEquals(0.91, result.confidence());
        assertTrue(result.humanReviewRequired());
        server.verify();
    }

    @Test
    void refusesToCallGroqWhenAnalysisIsDisabled() {
        GroqVisionClient client = new GroqVisionClient(
                RestClient.builder().build(), new ObjectMapper(), false, "", "qwen/qwen3.8-27b");

        ResponseStatusException exception = assertThrows(ResponseStatusException.class,
                () -> client.analyze(new SanitizedImage(new byte[]{1}, "image/jpeg", 1, 1)));

        assertEquals(503, exception.getStatusCode().value());
    }
}
