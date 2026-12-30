package org.huellamap.reports.external;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.networknt.schema.JsonSchema;
import com.networknt.schema.JsonSchemaFactory;
import com.networknt.schema.SchemaValidatorsConfig;
import com.networknt.schema.SpecVersion;
import org.huellamap.reports.domain.ReportType;
import org.huellamap.reports.domain.Sex;
import org.huellamap.reports.domain.Species;
import org.huellamap.reports.external.AssessedPost.Action;
import org.huellamap.reports.external.AssessedPost.Kind;
import org.huellamap.reports.external.AssessedPost.Match;
import org.huellamap.reports.external.AssessedPost.Proposal;
import org.huellamap.reports.external.AssessedPost.Result;
import org.huellamap.reports.external.AssessedPost.Source;
import org.huellamap.reports.external.AssessedPost.Target;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.io.InputStream;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/** Reads post.assessed with the schema of contracts/events/deduplication. A test fails if the copy is different. */
@Component
public class AssessedPostReader {
    static final String SCHEMA = "/schemas/post-assessed-v1.json";

    /** The message can never be processed. It says the broken rule and never the content. */
    public static class InvalidMessage extends RuntimeException {
        InvalidMessage(String rule) {
            super("invalid_message " + rule);
        }
    }

    private final ObjectMapper json;
    private final JsonSchema schema;

    public AssessedPostReader(ObjectMapper json) throws IOException {
        this.json = json;
        try (InputStream copy = AssessedPostReader.class.getResourceAsStream(SCHEMA)) {
            schema = JsonSchemaFactory.getInstance(SpecVersion.VersionFlag.V202012).getSchema(copy,
                    SchemaValidatorsConfig.builder().formatAssertionsEnabled(true).build());
        }
    }

    public AssessedPost read(byte[] body) {
        JsonNode event;
        try {
            event = json.readTree(body);
        } catch (IOException exception) {
            throw new InvalidMessage("not_json");
        }
        if (event == null || !event.isObject()) {
            throw new InvalidMessage("not_an_object");
        }
        var errors = schema.validate(event);
        if (!errors.isEmpty()) {
            throw new InvalidMessage(errors.iterator().next().getType());
        }
        JsonNode payload = event.get("payload");
        JsonNode post = payload.get("post");
        if (!event.get("aggregateId").equals(payload.get("postId")) || !post.get("postId").equals(payload.get("postId"))) {
            throw new InvalidMessage("aggregate");
        }
        JsonNode duplicate = payload.get("duplicateOf");
        if ((id(payload, "result", Result.class) == Result.EXACT_DUPLICATE) == duplicate.isNull()) {
            throw new InvalidMessage("duplicate_of");
        }
        return new AssessedPost(uuid(event, "eventId"), uuid(payload, "postId"), uuid(payload, "correlationId"),
                payload.get("revision").intValue(), id(payload, "result", Result.class),
                duplicate.isNull() ? null : new Target(id(duplicate, "kind", Kind.class), uuid(duplicate, "id")),
                matches(payload.get("matches")), id(payload, "recommendation", Action.class), texts(payload.get("reasons")),
                versions(payload.get("versions")), proposal(payload, post), sources(payload.get("sources")),
                time(post, "postedAt"));
    }

    private static List<Match> matches(JsonNode rows) {
        List<Match> matches = new ArrayList<>();
        rows.forEach(row -> matches.add(new Match(id(row, "kind", Kind.class), uuid(row, "id"), id(row, "result", Result.class),
                row.get("score").doubleValue(), texts(row.get("conflicts")))));
        return matches;
    }

    private static Proposal proposal(JsonNode payload, JsonNode post) {
        JsonNode animal = post.get("animal");
        JsonNode place = payload.get("location");
        String type = value(animal, "type");
        String species = value(animal, "species");
        String sex = value(animal, "sex");
        JsonNode colors = animal.get("colors").get("value");
        return new Proposal(type == null ? null : ReportType.valueOf(type), species == null ? null : Species.valueOf(species),
                sex == null ? null : Sex.valueOf(sex), value(animal, "size"), value(animal, "ageRange"),
                colors.isNull() ? List.of() : texts(colors), value(animal, "description"), value(animal, "location"),
                place.isNull() ? null : place.get("latitude").doubleValue(), place.isNull() ? null : place.get("longitude").doubleValue(),
                animal.get("type").get("confidence").doubleValue(), animal.get("species").get("confidence").doubleValue(),
                post.get("relevance").get("relevant").booleanValue(), post.get("relevance").get("confidence").doubleValue(),
                post.get("images").size());
    }

    /** The name of a profile is the name of a person, so it is not kept. */
    private static List<Source> sources(JsonNode rows) {
        List<Source> sources = new ArrayList<>();
        rows.forEach(row -> sources.add(new Source(row.get("platform").textValue(), row.get("url").textValue(),
                "PROFILE".equals(row.get("type").textValue()) || !row.has("name") ? null : row.get("name").textValue(),
                time(row, "publishedAt"))));
        return sources;
    }

    private static Map<String, String> versions(JsonNode node) {
        Map<String, String> versions = new LinkedHashMap<>();
        node.properties().forEach(entry -> versions.put(entry.getKey(), entry.getValue().textValue()));
        return versions;
    }

    private static List<String> texts(JsonNode rows) {
        List<String> texts = new ArrayList<>();
        rows.forEach(row -> texts.add(row.textValue()));
        return texts;
    }

    private static String value(JsonNode animal, String field) {
        return animal.get(field).get("value").textValue();
    }

    private static UUID uuid(JsonNode node, String field) {
        return UUID.fromString(node.get(field).textValue());
    }

    private static Instant time(JsonNode node, String field) {
        return OffsetDateTime.parse(node.get(field).textValue()).toInstant();
    }

    private static <T extends Enum<T>> T id(JsonNode node, String field, Class<T> type) {
        return Enum.valueOf(type, node.get(field).textValue());
    }
}
