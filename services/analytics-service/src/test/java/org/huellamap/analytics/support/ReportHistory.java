package org.huellamap.analytics.support;

import org.huellamap.analytics.support.Events.ReportState;

import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.temporal.TemporalAdjusters;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Random;
import java.util.TreeMap;
import java.util.UUID;
import java.util.function.Predicate;

/**
 * A deterministic event history of many reports, plus the ground truth of each report's final
 * state. Expected indicators are computed here in plain Java from the truth, independently of the
 * production SQL, so a test compares two separate computations.
 *
 * <p>The history mixes schema 1 and schema 2, category changes, every closure reason, moderation
 * removals, snapshots, closures delivered before creations, and a separate list of noise events
 * (exact redeliveries and older versions) that must not change any figure.
 */
public final class ReportHistory {
    public static final ZoneId ZONE = ZoneId.of("America/Guayaquil");
    public static final List<String> LOCALITIES = List.of("Iñaquito", "La Mariscal", "Cumbayá", "Conocoto");
    public static final String SMALL_LOCALITY = "Tumbaco";
    public static final Instant FUTURE = Instant.parse("2031-01-01T00:00:00Z");
    public static final Instant PAST = Instant.parse("2026-10-20T00:00:00Z");
    private static final String[] TYPES = {"LOST", "FOUND", "SIGHTED", "ADOPTION"};
    private static final String[] SPECIES = {"DOG", "CAT", "OTHER"};
    private static final String[] SIZES = {"Mediano", "pequeña", "GRANDE", "Ej. mediano", "llamar al dueño"};
    private static final String[] SIZE_CATEGORIES = {"MEDIUM", "SMALL", "LARGE", "MEDIUM", "OTHER"};

    /** Final state of one report as Reports holds it. */
    public record Truth(UUID id, int schema, String type, String species, String locality, String size,
                        String status, String reason, Instant createdAt, Instant validUntil, Instant closedAt) {
    }

    private final List<FixtureEvent> events = new ArrayList<>();
    private final List<FixtureEvent> noise = new ArrayList<>();
    private final List<Truth> truths = new ArrayList<>();

    public static ReportHistory generate(int fullReports, int minimalReports, long seed) {
        ReportHistory history = new ReportHistory();
        Random random = new Random(seed);
        Instant base = Instant.parse("2026-09-01T15:00:00Z");
        int index = 0;
        for (int i = 0; i < fullReports; i++, index++) {
            history.fullReport(random, i, base.plus(Duration.ofHours(index * 13L)));
        }
        for (int i = 0; i < minimalReports; i++, index++) {
            history.minimalReport(random, i, base.plus(Duration.ofHours(index * 13L)));
        }
        return history;
    }

    private void fullReport(Random random, int i, Instant createdAt) {
        UUID id = UUID.randomUUID();
        String locality = i < 2 ? SMALL_LOCALITY : LOCALITIES.get(i % LOCALITIES.size());
        int size = i % SIZES.length;
        Instant validUntil = i % 7 == 3 ? PAST : FUTURE;
        ReportState state = new ReportState(TYPES[i % TYPES.length], SPECIES[i % SPECIES.length], "FEMALE",
                SIZES[size], "Adulto", locality, "PUBLISHED", createdAt, validUntil, createdAt);
        List<FixtureEvent> sequence = new ArrayList<>();
        FixtureEvent created = Events.v2Report(UUID.randomUUID(), "ReportCreated", id, 0, state);
        sequence.add(created);
        long version = 0;

        // A third of the reports change category: the old group must lose them.
        if (i % 3 == 1) {
            version++;
            String newSpecies = SPECIES[(i + 1) % SPECIES.length];
            String newLocality = i < 2 ? SMALL_LOCALITY : LOCALITIES.get((i + 1) % LOCALITIES.size());
            state = state.with("species", newSpecies).with("locality", newLocality)
                    .with("updatedAt", createdAt.plus(Duration.ofHours(2)));
            sequence.add(Events.v2Report(UUID.randomUUID(), "ReportUpdated", id, version, state));
            // An older version delivered late: must be stale.
            noise.add(Events.v2Report(UUID.randomUUID(), "ReportCreated", id, 0,
                    state.with("species", SPECIES[(i + 2) % SPECIES.length]).with("updatedAt", createdAt)
                            .with("locality", LOCALITIES.get(0))));
        }

        String status = "PUBLISHED";
        String reason = null;
        Instant closedAt = null;
        int outcome = i % 6;
        if (outcome >= 2 && validUntil.equals(FUTURE)) {
            version++;
            reason = switch (outcome) {
                case 2, 3 -> "REUNITED";
                case 4 -> i % 4 == 0 ? "ADOPTED" : "EXPIRED"; // i = 4, 16, 28... adopted
                default -> i % 4 == 1 ? "REMOVED" : "ADOPTED"; // i = 5, 17, 29... removed
            };
            status = reason.equals("REMOVED") ? "REMOVED" : "CLOSED";
            FixtureEvent closed = Events.v2Closed(UUID.randomUUID(), id, version, reason);
            if (i % 5 == 0) {
                sequence.add(0, closed); // delivered before the creation
            } else {
                sequence.add(closed);
            }
            // Half of the closed reports are republished as snapshots, which state the closure time.
            if (i % 2 == 0) {
                closedAt = createdAt.plus(Duration.ofHours(13L * (i % 5 + 1)));
                sequence.add(Events.v2Report(UUID.randomUUID(), "ReportSnapshot", id, version,
                        state.with("status", status).with("updatedAt", closedAt)));
            }
        } else if (i % 4 == 0) {
            // Republication of a published report: same version, same content.
            sequence.add(Events.v2Report(UUID.randomUUID(), "ReportSnapshot", id, version, state));
        }
        events.addAll(sequence);
        noise.add(sequence.get(random.nextInt(sequence.size()))); // exact redelivery
        truths.add(new Truth(id, 2, state.type(), state.species(), state.locality(), SIZE_CATEGORIES[size], status,
                reason, createdAt, validUntil, closedAt));
    }

    private void minimalReport(Random random, int i, Instant createdAt) {
        UUID id = UUID.randomUUID();
        String type = TYPES[(i + 1) % TYPES.length];
        String species = SPECIES[i % SPECIES.length];
        List<FixtureEvent> sequence = new ArrayList<>();
        sequence.add(Events.v1Created(UUID.randomUUID(), id, type, species, createdAt));
        sequence.add(Events.v1Updated(UUID.randomUUID(), id));
        String status = "PUBLISHED";
        String reason = null;
        if (i % 2 == 0) {
            reason = i % 4 == 0 ? "REUNITED" : "EXPIRED";
            status = "CLOSED";
            sequence.add(Events.v1Closed(UUID.randomUUID(), id, reason));
        }
        events.addAll(sequence);
        noise.add(sequence.get(random.nextInt(sequence.size())));
        truths.add(new Truth(id, 1, type, species, null, null, status, reason, createdAt, null, null));
    }

    public List<FixtureEvent> events() {
        return Collections.unmodifiableList(events);
    }

    public List<FixtureEvent> noise() {
        return Collections.unmodifiableList(noise);
    }

    public List<Truth> truths() {
        return Collections.unmodifiableList(truths);
    }

    // ---- Expected indicators -------------------------------------------------------------------

    public List<Truth> cohort(LocalDate from, LocalDate to, Predicate<Truth> filter) {
        Instant start = from.atStartOfDay(ZONE).toInstant();
        Instant end = to.plusDays(1).atStartOfDay(ZONE).toInstant();
        return truths.stream()
                .filter(t -> !t.createdAt().isBefore(start) && t.createdAt().isBefore(end))
                .filter(t -> !t.status().equals("REMOVED"))
                .filter(filter)
                .toList();
    }

    public long removed(LocalDate from, LocalDate to, Predicate<Truth> filter) {
        Instant start = from.atStartOfDay(ZONE).toInstant();
        Instant end = to.plusDays(1).atStartOfDay(ZONE).toInstant();
        return truths.stream()
                .filter(t -> !t.createdAt().isBefore(start) && t.createdAt().isBefore(end))
                .filter(t -> t.status().equals("REMOVED")).filter(filter).count();
    }

    public static Map<String, Long> countBy(List<Truth> cohort, java.util.function.Function<Truth, String> key) {
        Map<String, Long> counts = new TreeMap<>();
        cohort.forEach(t -> counts.merge(key.apply(t) == null ? "UNKNOWN" : key.apply(t), 1L, Long::sum));
        return counts;
    }

    /** Locality distribution with groups below {@code minimum} merged, as the API does. */
    public static Map<String, Long> localities(List<Truth> cohort, int minimum) {
        Map<String, Long> raw = countBy(cohort, Truth::locality);
        Map<String, Long> merged = new TreeMap<>();
        raw.forEach((key, count) -> {
            if (!key.equals("UNKNOWN") && count < minimum) {
                merged.merge("OTHER_LOCALITIES", count, Long::sum);
            } else {
                merged.put(key, count);
            }
        });
        return merged;
    }

    public static String statusBucket(Truth t, Instant now) {
        if (t.status().equals("CLOSED")) {
            return "CLOSED";
        }
        if (t.validUntil() == null) {
            return "VALIDITY_UNKNOWN";
        }
        return t.validUntil().isAfter(now) ? "ACTIVE" : "EXPIRED_WITHOUT_CLOSURE";
    }

    public static boolean declaredResolution(Truth t) {
        return t.status().equals("CLOSED") && ("REUNITED".equals(t.reason()) || "ADOPTED".equals(t.reason()));
    }

    /** Hours to resolution of the cohort's declared resolutions that have a closure time, sorted. */
    public static List<Double> resolutionHours(List<Truth> cohort) {
        List<Double> hours = new ArrayList<>(cohort.stream()
                .filter(ReportHistory::declaredResolution)
                .filter(t -> t.closedAt() != null)
                .map(t -> Duration.between(t.createdAt(), t.closedAt()).toSeconds() / 3600.0)
                .toList());
        Collections.sort(hours);
        return hours;
    }

    /** PostgreSQL percentile_cont: linear interpolation between the closest ranks. */
    public static double percentile(List<Double> sorted, double fraction) {
        double position = fraction * (sorted.size() - 1);
        int lower = (int) Math.floor(position);
        int upper = (int) Math.ceil(position);
        double value = sorted.get(lower) + (sorted.get(upper) - sorted.get(lower)) * (position - lower);
        return Math.round(value * 10.0) / 10.0;
    }

    // ---- Expected privacy, reimplemented independently of PrivacyPolicy -------------------------

    /** Accent and case insensitive, like the API's locality filter. */
    public static String fold(String text) {
        return text == null ? null : java.text.Normalizer.normalize(text.strip(), java.text.Normalizer.Form.NFD)
                .replaceAll("\\p{M}", "").toLowerCase(java.util.Locale.ROOT).replaceAll("\\s+", " ");
    }

    public static Predicate<Truth> filter(String type, String species, String locality) {
        return t -> (type == null || type.equals(t.type())) && (species == null || species.equals(t.species()))
                && (locality == null || fold(locality).equals(fold(t.locality())));
    }

    /**
     * Whether the API may publish the query: cohort of at least k, and for every creation month the
     * query's own count and its difference with each broader query (dropping filters) are 0 or ≥ k,
     * counting removed reports too.
     */
    public boolean allowed(LocalDate from, LocalDate to, String type, String species, String locality, int k) {
        if (cohort(from, to, filter(type, species, locality)).size() < k) {
            return false;
        }
        List<Predicate<Truth>> broader = new ArrayList<>();
        for (String ty : type == null ? new String[]{null} : new String[]{type, null}) {
            for (String sp : species == null ? new String[]{null} : new String[]{species, null}) {
                for (String lo : locality == null ? new String[]{null} : new String[]{locality, null}) {
                    broader.add(filter(ty, sp, lo));
                }
            }
        }
        Predicate<Truth> own = filter(type, species, locality);
        Instant start = from.atStartOfDay(ZONE).toInstant();
        Instant end = to.plusDays(1).atStartOfDay(ZONE).toInstant();
        Map<LocalDate, List<Truth>> months = new TreeMap<>();
        truths.stream().filter(t -> !t.createdAt().isBefore(start) && t.createdAt().isBefore(end))
                .forEach(t -> months.computeIfAbsent(month(t.createdAt()), m -> new ArrayList<>()).add(t));
        for (List<Truth> month : months.values()) {
            long ownCount = month.stream().filter(own).count();
            if (ownCount != 0 && ownCount < k) {
                return false;
            }
            for (Predicate<Truth> wider : broader) {
                long difference = month.stream().filter(wider).count() - ownCount;
                if (difference != 0 && difference < k) {
                    return false;
                }
            }
        }
        return true;
    }

    /** Values below k withheld (null); if exactly one is, the smallest other non-zero value too. */
    public static List<Long> publish(List<Long> values, int k) {
        List<Long> out = new ArrayList<>(values);
        List<Integer> hidden = new ArrayList<>();
        for (int i = 0; i < out.size(); i++) {
            if (out.get(i) > 0 && out.get(i) < k) {
                out.set(i, null);
                hidden.add(i);
            }
        }
        if (hidden.size() == 1) {
            Integer smallest = null;
            for (int i = 0; i < out.size(); i++) {
                if (out.get(i) != null && out.get(i) > 0 && (smallest == null || out.get(i) < out.get(smallest))) {
                    smallest = i;
                }
            }
            if (smallest != null) {
                out.set(smallest, null);
            }
        }
        return out;
    }

    /** Values of a group published only if its total is: else every non-zero value is withheld. */
    public static List<Long> publishUnder(Long total, List<Long> values, int k) {
        return total == null ? values.stream().map(v -> v == 0 ? 0L : (Long) null).toList() : publish(values, k);
    }

    /** A distribution as the API orders it (count descending, then key) with values published. */
    public static List<Map.Entry<String, Long>> publishedBuckets(Map<String, Long> counts, int k) {
        List<Map.Entry<String, Long>> sorted = new ArrayList<>(counts.entrySet());
        sorted.sort(Map.Entry.<String, Long>comparingByValue().reversed().thenComparing(Map.Entry.comparingByKey()));
        List<Long> values = publish(sorted.stream().map(Map.Entry::getValue).toList(), k);
        List<Map.Entry<String, Long>> out = new ArrayList<>();
        for (int i = 0; i < sorted.size(); i++) {
            out.add(new java.util.AbstractMap.SimpleEntry<>(sorted.get(i).getKey(), values.get(i)));
        }
        return out;
    }

    public static LocalDate month(Instant instant) {
        return instant.atZone(ZONE).toLocalDate().with(TemporalAdjusters.firstDayOfMonth());
    }

    /** Declared resolutions with a known closure time, per calendar month of that time. */
    public static Map<LocalDate, Long> resolutionsPerMonth(List<Truth> cohort) {
        Map<LocalDate, Long> months = new TreeMap<>();
        cohort.stream().filter(ReportHistory::declaredResolution).filter(t -> t.closedAt() != null)
                .map(t -> t.closedAt().atZone(ZONE).toLocalDate().with(TemporalAdjusters.firstDayOfMonth()))
                .forEach(month -> months.merge(month, 1L, Long::sum));
        return months;
    }

    /** Reports created per calendar month of the service time zone. */
    public static Map<LocalDate, Long> createdPerMonth(List<Truth> cohort) {
        Map<LocalDate, Long> months = new LinkedHashMap<>();
        cohort.stream().map(t -> t.createdAt().atZone(ZONE).toLocalDate().with(TemporalAdjusters.firstDayOfMonth()))
                .sorted().forEach(month -> months.merge(month, 1L, Long::sum));
        return months;
    }
}
