package org.huellamap.search.domain;

import java.util.List;
import java.util.Objects;
import java.util.Set;

/**
 * A validated public search. Visibility (published and not expired) is not a criterion: it is
 * always enforced by the index reader.
 */
public record SearchCriteria(
        String text,
        Set<ReportType> types,
        Set<Species> species,
        Set<Sex> sexes,
        String breed,
        List<String> colors,
        String locality,
        String size,
        String ageRange,
        GeoFilter near,
        SortOrder sort,
        PageRequest page) {

    public static final int MAX_TEXT_LENGTH = 200;

    public SearchCriteria {
        text = normalize(text, MAX_TEXT_LENGTH, "q");
        types = types == null ? Set.of() : Set.copyOf(types);
        species = species == null ? Set.of() : Set.copyOf(species);
        sexes = sexes == null ? Set.of() : Set.copyOf(sexes);
        breed = normalize(breed, ReportDocument.MAX_SHORT_TEXT_LENGTH, "breed");
        locality = normalize(locality, ReportDocument.MAX_LOCALITY_LENGTH, "locality");
        size = normalize(size, ReportDocument.MAX_SHORT_TEXT_LENGTH, "size");
        ageRange = normalize(ageRange, ReportDocument.MAX_SHORT_TEXT_LENGTH, "ageRange");
        colors = colors == null ? List.of() : colors.stream()
                .map(color -> normalize(color, 32, "color"))
                .filter(Objects::nonNull)
                .distinct()
                .toList();
        if (colors.size() > ReportDocument.MAX_COLORS) {
            throw new InvalidSearchException("At most 5 colors can be combined.");
        }
        page = page == null ? PageRequest.first() : page;
        if (sort == null) {
            sort = text == null ? SortOrder.NEWEST : SortOrder.RELEVANCE;
        }
        if (sort == SortOrder.DISTANCE && near == null) {
            throw new InvalidSearchException("Sorting by distance requires a location.");
        }
        if (sort == SortOrder.RELEVANCE && text == null) {
            throw new InvalidSearchException("Sorting by relevance requires a text query.");
        }
    }

    private static String normalize(String value, int maxLength, String field) {
        if (value == null || value.isBlank()) {
            return null;
        }
        String text = value.strip();
        if (text.length() > maxLength) {
            throw new InvalidSearchException(field + " exceeds " + maxLength + " characters.");
        }
        return text;
    }

    /** Reports within {@code radiusMeters} of {@code center}. */
    public record GeoFilter(GeoLocation center, double radiusMeters) {
        public static final double MAX_RADIUS_METERS = 100_000;

        public GeoFilter {
            Objects.requireNonNull(center, "center");
            if (!(radiusMeters > 0) || radiusMeters > MAX_RADIUS_METERS) {
                throw new InvalidSearchException("radiusMeters must be greater than 0 and at most 100000.");
            }
        }
    }

    public enum SortOrder {
        RELEVANCE, NEWEST, OLDEST, EXPIRING_SOON, DISTANCE
    }

    /** Zero-based offset pagination, bounded by the index result window. */
    public record PageRequest(int number, int size) {
        public static final int MAX_SIZE = 50;
        public static final int DEFAULT_SIZE = 20;
        public static final int MAX_RESULT_WINDOW = 10_000;

        public PageRequest {
            if (number < 0) {
                throw new InvalidSearchException("page must be zero or positive.");
            }
            if (size < 1 || size > MAX_SIZE) {
                throw new InvalidSearchException("size must be between 1 and 50.");
            }
            if ((long) number * size + size > MAX_RESULT_WINDOW) {
                throw new InvalidSearchException("Only the first 10000 results can be paged; refine the search.");
            }
        }

        public static PageRequest first() {
            return new PageRequest(0, DEFAULT_SIZE);
        }

        public int offset() {
            return number * size;
        }
    }
}
