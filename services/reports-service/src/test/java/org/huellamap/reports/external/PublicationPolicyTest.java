package org.huellamap.reports.external;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.external.AssessedPost.Action;
import org.huellamap.reports.external.AssessedPostReader.InvalidMessage;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class PublicationPolicyTest {
    private static final Instant NOW = Instant.parse("2026-12-29T12:00:00Z");
    private static final ObjectMapper JSON = new ObjectMapper();
    private final PublicationPolicy policy = new PublicationPolicy(0.85, 0.9, Duration.ofDays(30));
    private final AssessedPostReader reader;

    PublicationPolicyTest() throws Exception {
        reader = new AssessedPostReader(JSON);
    }

    @Test
    void theCopyOfTheContractIsTheSame() throws Exception {
        try (var copy = getClass().getResourceAsStream(AssessedPostReader.SCHEMA)) {
            assertThat(JSON.readTree(copy)).isEqualTo(JSON.readTree(
                    Files.readString(Path.of("..", "..", "contracts", "events", "deduplication", "v1", "schema.json"))));
        }
    }

    @Test
    void aClearNewPostWouldBePublished() throws Exception {
        var evaluation = policy.evaluate(reader.read(AssessedPosts.post().bytes()), false, NOW);
        assertThat(evaluation.action()).isEqualTo(Action.PUBLISH);
        assertThat(evaluation.reasons()).isEmpty();
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "/payload/post/animal/species/confidence | 0.5 | low_confidence",
            "/payload/post/relevance/confidence | 0.5 | low_relevance",
            "/payload/post/postedAt | \"2026-10-01T10:00:00Z\" | old_post",
            "/payload/location | null | unknown_location",
            "/payload/post/animal/description/value | \"Llamar al 099 123 4567\" | possible_contact_data",
            "/payload/reasons | [\"case_may_be_closed\"] | case_may_be_closed",
            "/payload/result | \"PROBABLE_DUPLICATE\" | suspected_duplicate"})
    void oneDoubtIsEnoughForAReview(String path, String value, String reason) throws Exception {
        var evaluation = policy.evaluate(reader.read(AssessedPosts.post().set(path, value).bytes()), false, NOW);
        assertThat(evaluation.action()).isEqualTo(Action.REVIEW);
        assertThat(evaluation.reasons()).contains(reason);
    }

    @Test
    void aDuplicateNeedsAnOpenReportWithoutContradictions() throws Exception {
        String report = "30000000-0000-4000-8000-000000000001";
        AssessedPost post = reader.read(AssessedPosts.post().duplicateOf(report).bytes());
        assertThat(policy.evaluate(post, true, NOW).action()).isEqualTo(Action.ADD_SOURCE);
        assertThat(policy.evaluate(post, false, NOW).reasons()).containsExactly("duplicate_not_available");
        AssessedPost contradictory = reader.read(AssessedPosts.post().duplicateOf(report)
                .set("/payload/matches/0/conflicts", "[\"date\"]").bytes());
        assertThat(policy.evaluate(contradictory, true, NOW).reasons()).containsExactly("contradictory_evidence");
    }

    @ParameterizedTest
    @ValueSource(strings = {"escribir a ana@example.test", "llama al 0991234567", "+593 99 123 4567", "ver www.ejemplo.test",
            "https://ejemplo.test/x", "@mascotas", "wa.me/1"})
    void findsContactData(String text) {
        assertThat(ContactData.in(text)).isTrue();
    }

    @ParameterizedTest
    @ValueSource(strings = {"Perro de 3 años, se perdió el 20-12-2026 a las 15:30", "Collar con el número 12", "Calle 10 y Av. 6"})
    void doesNotConfuseDatesAndNumbers(String text) {
        assertThat(ContactData.in(text)).isFalse();
    }

    @Test
    void invalidMessagesSayTheRuleAndNotTheContent() throws Exception {
        assertThatThrownBy(() -> reader.read("secreto".getBytes())).isInstanceOf(InvalidMessage.class).hasMessage("invalid_message not_json");
        for (String[] change : new String[][]{{"/payload/revision", "0"}, {"/payload/secreto", "1"}, {"/payload/schemaVersion", "2"},
                {"/aggregateId", "\"10000000-0000-4000-8000-00000000000f\""}, {"/payload/result", "\"EXACT_DUPLICATE\""}}) {
            byte[] body = AssessedPosts.post().set(change[0], change[1]).bytes();
            assertThatThrownBy(() -> reader.read(body)).isInstanceOf(InvalidMessage.class).message().doesNotContain("secreto");
        }
    }

    @Test
    void theNameOfAProfileIsNotKept() throws Exception {
        AssessedPost post = reader.read(AssessedPosts.post().set("/payload/sources/0/type", "\"PROFILE\"").bytes());
        assertThat(post.sources().getFirst().name()).isNull();
        JsonNode stored = JSON.valueToTree(post.proposal());
        assertThat(stored.toString()).doesNotContain("texto sintético");
    }
}
