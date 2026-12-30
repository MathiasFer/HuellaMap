package org.huellamap.map.application;

import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import org.huellamap.map.domain.BoundingBox;
import org.huellamap.map.domain.DensityPolicy;
import org.huellamap.map.domain.DensityPolicy.CellCount;
import org.huellamap.map.domain.GridArea;
import org.huellamap.map.domain.InvalidMapQueryException;
import org.huellamap.map.domain.MapFilters;

import java.time.Clock;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Answers map queries through a small in-process cache, bounded by the number of items it holds.
 *
 * <p>Every projection change starts a new cache generation. The generation is read before the
 * query and is part of the key, so an answer computed while an event was being applied can never be
 * served as current. The short lifetime bounds the staleness when another instance of the service
 * consumed the event, and when a report expires.
 */
public class MapQueryService {
    private final MapReader reader;
    private final DensityPolicy policy;
    private final boolean sourceFilterEnabled;
    private final Clock clock;
    private final AtomicLong generation = new AtomicLong();
    private final Cache<Key, Object> cache;

    public MapQueryService(MapReader reader, DensityPolicy policy, boolean sourceFilterEnabled, Clock clock,
                           Duration lifetime, long maximumItems) {
        this.reader = reader;
        this.policy = policy;
        this.sourceFilterEnabled = sourceFilterEnabled;
        this.clock = clock;
        this.cache = Caffeine.newBuilder().expireAfterWrite(lifetime).maximumWeight(maximumItems)
                .weigher((Key key, Object value) -> weight(value)).recordStats().build();
    }

    public List<MapReader.Group> groups(BoundingBox box, int zoom, MapFilters filters) {
        checkSources(filters);
        GridArea area = GridArea.clusters(box, zoom);
        return ((Groups) cache.get(new Key(generation.get(), Kind.GROUPS, area, null, filters),
                key -> new Groups(reader.groups(area, filters, clock.instant())))).items();
    }

    public Density density(BoundingBox box, int zoom, MapFilters filters) {
        checkSources(filters);
        GridArea area = GridArea.density(box, zoom);
        GridArea ranking = GridArea.topAreas(box, zoom);
        return (Density) cache.get(new Key(generation.get(), Kind.DENSITY, area, ranking, filters), key -> {
            var now = clock.instant();
            List<CellCount> cells = reader.density(area, filters, now);
            List<CellCount> publishable = policy.publishable(cells);
            return new Density(area, ranking, policy.minimumReports(), publishable.size() < cells.size(), publishable,
                    policy.top(reader.density(ranking, filters, now)));
        });
    }

    public void invalidate() {
        generation.incrementAndGet();
        cache.invalidateAll();
    }

    public Cache<?, ?> cache() {
        return cache;
    }

    private void checkSources(MapFilters filters) {
        if (!filters.sources().isEmpty() && !sourceFilterEnabled) {
            throw new InvalidMapQueryException(InvalidMapQueryException.Reason.SOURCE_UNAVAILABLE);
        }
    }

    private static int weight(Object value) {
        return 1 + (value instanceof Groups groups
                ? groups.items().stream().mapToInt(group -> 1 + group.reports().size()).sum()
                : ((Density) value).cells().size());
    }

    private enum Kind { GROUPS, DENSITY }

    private record Key(long generation, Kind kind, GridArea area, GridArea ranking, MapFilters filters) {
    }

    private record Groups(List<MapReader.Group> items) {
    }

    /** @param withheld whether some cell was left out for having too few reports */
    public record Density(GridArea area, GridArea ranking, int minimumReports, boolean withheld,
                          List<CellCount> cells, List<CellCount> topAreas) {
    }
}
