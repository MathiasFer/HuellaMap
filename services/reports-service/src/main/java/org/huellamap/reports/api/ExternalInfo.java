package org.huellamap.reports.api;

import com.fasterxml.jackson.annotation.JsonInclude;

import java.time.Instant;
import java.util.List;

/**
 * Where a report comes from. {@code external} is true when nobody of HuellaMap wrote it: its place is approximate and
 * contact happens in the original publication.
 */
public record ExternalInfo(boolean external, List<Source> sources) {
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record Source(String platform, String url, String name, Instant publishedAt) {
    }
}
