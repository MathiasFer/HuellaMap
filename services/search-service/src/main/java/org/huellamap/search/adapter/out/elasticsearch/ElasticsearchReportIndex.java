package org.huellamap.search.adapter.out.elasticsearch;

import co.elastic.clients.elasticsearch.ElasticsearchClient;
import co.elastic.clients.elasticsearch._types.DistanceUnit;
import co.elastic.clients.elasticsearch._types.ElasticsearchException;
import co.elastic.clients.elasticsearch._types.FieldValue;
import co.elastic.clients.elasticsearch._types.Refresh;
import co.elastic.clients.elasticsearch._types.SortOptions;
import co.elastic.clients.elasticsearch._types.SortOrder;
import co.elastic.clients.elasticsearch._types.VersionType;
import co.elastic.clients.elasticsearch._types.query_dsl.BoolQuery;
import co.elastic.clients.elasticsearch._types.query_dsl.Operator;
import co.elastic.clients.elasticsearch._types.query_dsl.Query;
import co.elastic.clients.elasticsearch._types.query_dsl.TextQueryType;
import co.elastic.clients.elasticsearch.core.SearchResponse;
import co.elastic.clients.elasticsearch.core.search.Hit;
import co.elastic.clients.transport.TransportException;
import org.elasticsearch.client.ResponseException;
import org.huellamap.search.application.IndexOperation;
import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.application.PermanentIndexingException;
import org.huellamap.search.application.port.out.ReportIndexReader;
import org.huellamap.search.application.port.out.ReportIndexWriter;
import org.huellamap.search.domain.GeoLocation;
import org.huellamap.search.domain.ReportDocument;
import org.huellamap.search.domain.SearchCriteria;
import org.huellamap.search.domain.SearchResult;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;

/** Elasticsearch adapter for both sides of the projection (repository for public report documents). */
public class ElasticsearchReportIndex implements ReportIndexWriter, ReportIndexReader {
    static final List<String> TEXT_FIELDS = List.of(
            "description", "breed.text^3", "colors.text^2", "locality.text^2", "size.text", "ageRange.text");
    private static final double EARTH_RADIUS_METERS = 6_371_008.8;

    private final ElasticsearchClient client;
    private final String readAlias;
    private final Refresh refresh;

    public ElasticsearchReportIndex(ElasticsearchClient client, String readAlias, boolean refreshOnWrite) {
        this.client = client;
        this.readAlias = readAlias;
        this.refresh = refreshOnWrite ? Refresh.WaitFor : Refresh.False;
    }

    @Override
    public Result apply(IndexOperation operation) {
        try {
            if (operation.isDelete()) {
                client.delete(request -> request
                        .index(operation.target().indexName())
                        .id(operation.reportId().toString())
                        .version(operation.version())
                        .versionType(VersionType.ExternalGte)
                        .refresh(refresh));
            } else {
                client.index(request -> request
                        .index(operation.target().indexName())
                        .id(operation.reportId().toString())
                        .document(IndexedReport.from(operation.document(), operation.version()))
                        // external_gte: replaying the same version is accepted, an older one is rejected.
                        .version(operation.version())
                        .versionType(VersionType.ExternalGte)
                        .refresh(refresh));
            }
            return Result.WRITTEN;
        } catch (ElasticsearchException exception) {
            if (exception.status() == 409) {
                // The index holds a newer version. Never fall back to an unversioned write or delete.
                return Result.SUPERSEDED;
            }
            if (operation.isDelete() && exception.status() == 404
                    && !"index_not_found_exception".equals(exception.error().type())) {
                return Result.WRITTEN;
            }
            if (isPermanent(exception)) {
                throw new PermanentIndexingException("Elasticsearch rejected the operation: "
                        + exception.error().type(), exception);
            }
            throw exception;
        } catch (IOException exception) {
            // Some endpoints (delete) surface HTTP errors as transport exceptions instead.
            int status = statusOf(exception);
            if (status == 409) {
                return Result.SUPERSEDED;
            }
            if (operation.isDelete() && status == 404 && generationExists(operation.target())) {
                return Result.WRITTEN;
            }
            if (status == 400 || status == 413) {
                throw new PermanentIndexingException("Elasticsearch rejected the operation with HTTP " + status + ".",
                        exception);
            }
            throw new UncheckedIOException("Elasticsearch write failed.", exception);
        }
    }

    private boolean generationExists(ProjectionTarget target) {
        try {
            return client.indices().exists(request -> request.index(target.indexName())).value();
        } catch (IOException exception) {
            throw new UncheckedIOException("Could not verify the index generation after a delete returned 404.", exception);
        }
    }

    static int statusOf(IOException exception) {
        if (exception instanceof TransportException transport) {
            return transport.statusCode();
        }
        if (exception instanceof ResponseException response) {
            return response.getResponse().getStatusLine().getStatusCode();
        }
        return -1;
    }

    /** Client errors that no retry can fix. 404 here means the index itself is missing: transient. */
    static boolean isPermanent(ElasticsearchException exception) {
        int status = exception.status();
        return status == 400 || status == 413;
    }

    @Override
    public SearchResult search(SearchCriteria criteria, Instant now) {
        try {
            SearchResponse<IndexedReport> response = client.search(request -> request
                    .index(readAlias)
                    .query(query(criteria, now))
                    .sort(sort(criteria))
                    .from(criteria.page().offset())
                    .size(criteria.page().size())
                    .trackTotalHits(total -> total.enabled(true)), IndexedReport.class);
            List<SearchResult.Hit> hits = new ArrayList<>();
            for (Hit<IndexedReport> hit : response.hits().hits()) {
                if (hit.source() == null) {
                    continue;
                }
                ReportDocument document = hit.source().toDocument();
                hits.add(new SearchResult.Hit(document, distance(criteria, document)));
            }
            long total = response.hits().total() == null ? hits.size() : response.hits().total().value();
            return new SearchResult(hits, total, criteria.page());
        } catch (IOException exception) {
            throw new UncheckedIOException("Elasticsearch search failed.", exception);
        }
    }

    static Query query(SearchCriteria criteria, Instant now) {
        BoolQuery.Builder bool = new BoolQuery.Builder();
        // Visibility is not optional: only published, unexpired reports are ever returned.
        bool.filter(f -> f.term(t -> t.field("status").value("PUBLISHED")));
        bool.filter(f -> f.range(r -> r.date(d -> d.field("validUntil").gt(now.toString()))));
        terms(bool, "type", criteria.types());
        terms(bool, "species", criteria.species());
        terms(bool, "sex", criteria.sexes());
        term(bool, "breed", criteria.breed());
        term(bool, "locality", criteria.locality());
        term(bool, "size", criteria.size());
        term(bool, "ageRange", criteria.ageRange());
        criteria.colors().forEach(color -> term(bool, "colors", color));
        if (criteria.near() != null) {
            GeoLocation center = criteria.near().center();
            bool.filter(f -> f.geoDistance(g -> g
                    .field("location")
                    .distance(criteria.near().radiusMeters() + "m")
                    .location(l -> l.latlon(p -> p.lat(center.latitude()).lon(center.longitude())))));
        }
        if (criteria.text() != null) {
            String text = criteria.text();
            // Precise matches (all terms across fields) rank first; the fuzzy clause tolerates typos.
            bool.must(m -> m.bool(b -> b
                    .should(s -> s.multiMatch(mm -> mm.query(text).fields(TEXT_FIELDS)
                            .type(TextQueryType.CrossFields).operator(Operator.And).boost(2.0f)))
                    .should(s -> s.multiMatch(mm -> mm.query(text).fields(TEXT_FIELDS)
                            .type(TextQueryType.BestFields).fuzziness("AUTO")))
                    .minimumShouldMatch("1")));
        }
        return Query.of(q -> q.bool(bool.build()));
    }

    static List<SortOptions> sort(SearchCriteria criteria) {
        List<SortOptions> sort = new ArrayList<>();
        switch (criteria.sort()) {
            case RELEVANCE -> {
                sort.add(SortOptions.of(s -> s.score(score -> score.order(SortOrder.Desc))));
                sort.add(field("createdAt", SortOrder.Desc));
            }
            case NEWEST -> sort.add(field("createdAt", SortOrder.Desc));
            case OLDEST -> sort.add(field("createdAt", SortOrder.Asc));
            case EXPIRING_SOON -> sort.add(field("validUntil", SortOrder.Asc));
            case DISTANCE -> {
                GeoLocation center = criteria.near().center();
                sort.add(SortOptions.of(s -> s.geoDistance(g -> g
                        .field("location")
                        .location(l -> l.latlon(p -> p.lat(center.latitude()).lon(center.longitude())))
                        .order(SortOrder.Asc)
                        .unit(DistanceUnit.Meters))));
            }
        }
        // Deterministic tie-breaker so that pages never overlap or skip equal-score documents.
        sort.add(field("id", SortOrder.Asc));
        return sort;
    }

    private static SortOptions field(String name, SortOrder order) {
        return SortOptions.of(s -> s.field(f -> f.field(name).order(order)));
    }

    private static void terms(BoolQuery.Builder bool, String field, Collection<? extends Enum<?>> values) {
        if (values.isEmpty()) {
            return;
        }
        List<FieldValue> fieldValues = values.stream().map(value -> FieldValue.of(value.name())).toList();
        bool.filter(f -> f.terms(t -> t.field(field).terms(v -> v.value(fieldValues))));
    }

    private static void term(BoolQuery.Builder bool, String field, String value) {
        if (value != null) {
            // Keyword fields use the "folded" normalizer, which also applies to term queries.
            bool.filter(f -> f.term(t -> t.field(field).value(value)));
        }
    }

    private static Double distance(SearchCriteria criteria, ReportDocument document) {
        if (criteria.near() == null || document.location() == null) {
            return null;
        }
        GeoLocation a = criteria.near().center();
        GeoLocation b = document.location();
        double dLat = Math.toRadians(b.latitude() - a.latitude());
        double dLon = Math.toRadians(b.longitude() - a.longitude());
        double h = Math.pow(Math.sin(dLat / 2), 2) + Math.cos(Math.toRadians(a.latitude()))
                * Math.cos(Math.toRadians(b.latitude())) * Math.pow(Math.sin(dLon / 2), 2);
        return Math.round(2 * EARTH_RADIUS_METERS * Math.asin(Math.sqrt(h)) * 10.0) / 10.0;
    }
}
