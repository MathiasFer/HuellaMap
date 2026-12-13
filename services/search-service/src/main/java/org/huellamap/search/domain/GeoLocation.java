package org.huellamap.search.domain;

/**
 * A WGS84 point. Search only stores the approximated form, matching the precision that the
 * Reports public API already exposes (three decimals, roughly 110 metres).
 */
public record GeoLocation(double latitude, double longitude) {
    private static final double PUBLIC_PRECISION = 1000.0;

    public GeoLocation {
        if (!Double.isFinite(latitude) || latitude < -90.0 || latitude > 90.0) {
            throw new IllegalArgumentException("Latitude must be between -90 and 90.");
        }
        if (!Double.isFinite(longitude) || longitude < -180.0 || longitude > 180.0) {
            throw new IllegalArgumentException("Longitude must be between -180 and 180.");
        }
    }

    /** Returns the public, privacy-preserving approximation of this point. */
    public GeoLocation approximate() {
        return new GeoLocation(round(latitude), round(longitude));
    }

    private static double round(double coordinate) {
        return Math.round(coordinate * PUBLIC_PRECISION) / PUBLIC_PRECISION;
    }
}
