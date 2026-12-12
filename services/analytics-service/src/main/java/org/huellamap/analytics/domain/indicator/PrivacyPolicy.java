package org.huellamap.analytics.domain.indicator;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Minimum group size (k) applied to every published figure, for every role.
 *
 * <p>Closure reasons, removals and resolution times are not public in Reports, while a report's
 * creation date, type, species and locality are. A figure about fewer than k reports could
 * therefore reveal the outcome of a specific, identifiable report. The rules:
 * <ol>
 *   <li><b>Cohort</b>: a query whose cohort has fewer than k reports is suppressed entirely,
 *       without saying how many it had.</li>
 *   <li><b>Differences</b>: queries cover whole months and have at most one value per filter, so
 *       each is a union of (month, type, species, locality) cells. For every month of the window,
 *       the query's own count and its difference with each query that drops some of its filters
 *       must be 0 or at least k (reports removed by moderation included). Otherwise the query is
 *       suppressed. Then the difference between any two allowed queries also has 0 or at least
 *       k reports per month, so differencing cannot isolate fewer than k reports.</li>
 *   <li><b>Cells</b>: inside a published result, a count between 1 and k-1 is withheld (null).
 *       When a group of counts adds up to a published total and only one is withheld, the
 *       smallest other non-zero count is withheld too, so it cannot be recovered by subtraction.</li>
 * </ol>
 * The guarantee is k-anonymity of counts, not differential privacy; see docs/analytics-service.md.
 */
public record PrivacyPolicy(int minimumGroupSize) {

    public PrivacyPolicy {
        if (minimumGroupSize < 2) {
            throw new IllegalArgumentException("The minimum group size must be at least 2.");
        }
    }

    /** True if {@code count} may be published on its own: zero, or at least k. */
    public boolean publishable(long count) {
        return count == 0 || count >= minimumGroupSize;
    }

    /** The count, or null when it must be withheld. */
    public Long single(long count) {
        return publishable(count) ? count : null;
    }

    /**
     * Rule 1 and 2.
     *
     * @param cohort         cohort size (removed reports excluded)
     * @param monthlyCounts  per month: the counts of {@link IndicatorQuery#withBroaderFilters()},
     *                       the query itself first
     */
    public boolean allows(long cohort, Map<?, long[]> monthlyCounts) {
        if (cohort < minimumGroupSize) {
            return false;
        }
        for (long[] counts : monthlyCounts.values()) {
            long own = counts[0];
            if (!publishable(own)) {
                return false;
            }
            for (int i = 1; i < counts.length; i++) {
                if (!publishable(counts[i] - own)) {
                    return false;
                }
            }
        }
        return true;
    }

    /** Rule 3 for a group of counts whose total is published. */
    public List<Long> suppress(List<Long> counts) {
        List<Long> published = new ArrayList<>(counts);
        int withheld = 0;
        for (int i = 0; i < published.size(); i++) {
            if (!publishable(published.get(i))) {
                published.set(i, null);
                withheld++;
            }
        }
        if (withheld == 1) {
            int smallest = -1;
            for (int i = 0; i < published.size(); i++) {
                Long value = published.get(i);
                if (value != null && value > 0 && (smallest < 0 || value < published.get(smallest))) {
                    smallest = i;
                }
            }
            if (smallest >= 0) {
                published.set(smallest, null);
            }
        }
        return published;
    }
}
