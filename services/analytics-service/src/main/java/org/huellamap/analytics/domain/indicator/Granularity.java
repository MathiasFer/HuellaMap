package org.huellamap.analytics.domain.indicator;

/** Trend bucket size. Weeks start on Monday (ISO). */
public enum Granularity {
    DAY(400), WEEK(3 * 366), MONTH(3 * 366);

    private final int maxRangeDays;

    Granularity(int maxRangeDays) {
        this.maxRangeDays = maxRangeDays;
    }

    /** Keeps a trend to a few hundred points. */
    public void check(IndicatorQuery query) {
        if (query.days() > maxRangeDays) {
            throw new InvalidIndicatorQueryException(InvalidIndicatorQueryException.Reason.GRANULARITY_TOO_FINE, "Granularity " + name() + " supports up to " + maxRangeDays
                    + " days; use a coarser granularity.");
        }
    }
}
