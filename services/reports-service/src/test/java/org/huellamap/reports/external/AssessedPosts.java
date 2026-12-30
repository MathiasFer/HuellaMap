package org.huellamap.reports.external;

import com.fasterxml.jackson.core.JsonPointer;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.util.UUID;

/** Synthetic post.assessed messages. */
final class AssessedPosts {
    private static final ObjectMapper JSON = new ObjectMapper();
    private final JsonNode event;

    private AssessedPosts(JsonNode event) {
        this.event = event;
    }

    static AssessedPosts post() throws IOException {
        try (var file = AssessedPosts.class.getResourceAsStream("/post-assessed.json")) {
            return new AssessedPosts(JSON.readTree(file));
        }
    }

    static AssessedPosts post(UUID id) throws IOException {
        return post().set("/aggregateId", '"' + id.toString() + '"').set("/payload/postId", '"' + id.toString() + '"')
                .set("/payload/post/postId", '"' + id.toString() + '"')
                .set("/payload/sources/0/url", "\"https://www.facebook.com/groups/ejemplo/posts/" + id + '"')
                .set("/payload/post/postedAt", '"' + java.time.Instant.now().minusSeconds(3600).toString() + '"');
    }

    AssessedPosts set(String path, String value) throws IOException {
        JsonPointer pointer = JsonPointer.compile(path);
        JsonNode parent = event.at(pointer.head());
        if (parent instanceof ArrayNode rows) {
            rows.set(pointer.last().getMatchingIndex(), JSON.readTree(value));
        } else {
            ((ObjectNode) parent).set(pointer.last().getMatchingProperty(), JSON.readTree(value));
        }
        return this;
    }

    AssessedPosts revision(int revision) throws IOException {
        return set("/payload/revision", String.valueOf(revision));
    }

    AssessedPosts recommend(String action) throws IOException {
        return set("/payload/recommendation", '"' + action + '"').set("/payload/reasons", "[]");
    }

    AssessedPosts duplicateOf(String report) throws IOException {
        return match(report, "EXACT_DUPLICATE").set("/payload/duplicateOf", "{\"kind\":\"NATIVE\",\"id\":\"" + report + "\"}");
    }

    AssessedPosts match(String report, String result) throws IOException {
        return set("/payload/result", '"' + result + '"').set("/payload/matches", """
                [{"kind":"NATIVE","id":"%s","result":"%s","band":"STRONG","score":0.95,"conflicts":[],
                  "signals":{"text":0.97,"sameText":true,"image":null,"days":0,"kilometers":0.2}}]""".formatted(report, result));
    }

    byte[] bytes() throws IOException {
        return JSON.writeValueAsBytes(event);
    }
}
