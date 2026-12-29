package org.huellamap.map.domain;

/** A visible area in degrees. It may not cross the 180th meridian. */
public record BoundingBox(double west, double south, double east, double north) {
    public BoundingBox {
        if (!(west >= -180 && east <= 180 && west < east) || !(south >= -90 && north <= 90 && south < north)) {
            throw new InvalidMapQueryException(InvalidMapQueryException.Reason.BOUNDS);
        }
    }
}
