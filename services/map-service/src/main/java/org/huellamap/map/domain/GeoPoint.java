package org.huellamap.map.domain;

import java.math.BigDecimal;
import java.math.RoundingMode;

/**
 * An approximate public location. Reports already publishes coordinates rounded to three decimals
 * (about 110 m); rounding again here changes nothing today and guarantees that a more precise
 * coordinate can never be stored or served by the map.
 */
public record GeoPoint(double latitude, double longitude) {
    public static final int DECIMALS = 3;

    public GeoPoint {
        if (!(latitude >= -90 && latitude <= 90) || !(longitude >= -180 && longitude <= 180)) {
            throw new IllegalArgumentException("Coordinates are out of range.");
        }
        latitude = approximate(latitude);
        longitude = approximate(longitude);
    }

    private static double approximate(double coordinate) {
        return BigDecimal.valueOf(coordinate).setScale(DECIMALS, RoundingMode.HALF_UP).doubleValue();
    }
}
