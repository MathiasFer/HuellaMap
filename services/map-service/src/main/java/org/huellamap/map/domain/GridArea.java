package org.huellamap.map.domain;

/**
 * A rectangle of whole cells of a fixed world grid in Web Mercator, the projection the web map
 * uses. Level {@code k} divides the world into 2^k by 2^k cells.
 *
 * <p>The grid never moves with the viewport and queries always cover whole cells. So groups stay
 * stable while the map is dragged, neighbouring viewports share cached answers and, most
 * important, nobody can count the reports of an area smaller than a cell by moving the viewport.
 */
public record GridArea(int level, long minColumn, long minRow, long maxColumn, long maxRow) {
    public static final int MIN_ZOOM = 0;
    public static final int MAX_ZOOM = 19;
    public static final double MINIMUM_DENSITY_CELL_METERS = 500;

    static final double WORLD_METERS = 2 * Math.PI * 6378137;
    private static final double MAX_LATITUDE = 85.05112877980659;
    /** Cells of 64 screen pixels: tiles are 256 pixels wide. */
    private static final int CLUSTER_LEVELS = 2;
    /** Cells of 32 screen pixels. */
    private static final int DENSITY_LEVELS = 3;
    private static final int TOP_AREA_LEVEL = 15;
    private static final long MAX_CLUSTER_CELLS = 4_096;
    private static final long MAX_DENSITY_CELLS = 16_384;

    public static GridArea clusters(BoundingBox box, int zoom) {
        return covering(box, checked(zoom) + CLUSTER_LEVELS).limitedTo(MAX_CLUSTER_CELLS);
    }

    /** Heatmap cells: never narrower than {@link #MINIMUM_DENSITY_CELL_METERS} on the ground. */
    public static GridArea density(BoundingBox box, int zoom) {
        return atLeastMinimumSize(box, checked(zoom) + DENSITY_LEVELS).limitedTo(MAX_DENSITY_CELLS);
    }

    /** Cells ranked as areas: about 1.2 km at the finest, so that they read as a neighbourhood. */
    public static GridArea topAreas(BoundingBox box, int zoom) {
        return atLeastMinimumSize(box, Math.min(checked(zoom) + DENSITY_LEVELS, TOP_AREA_LEVEL))
                .limitedTo(MAX_DENSITY_CELLS);
    }

    private static GridArea atLeastMinimumSize(BoundingBox box, int level) {
        GridArea area = covering(box, level);
        while (area.narrowestCellMeters() < MINIMUM_DENSITY_CELL_METERS && area.level > 0) {
            area = covering(box, area.level - 1);
        }
        return area;
    }

    private static GridArea covering(BoundingBox box, int level) {
        long last = (1L << level) - 1;
        return new GridArea(level,
                clamp(Math.floor(column(box.west(), level)), last), clamp(Math.floor(row(box.south(), level)), last),
                clamp(Math.ceil(column(box.east(), level)) - 1, last), clamp(Math.ceil(row(box.north(), level)) - 1, last));
    }

    private static int checked(int zoom) {
        if (zoom < MIN_ZOOM || zoom > MAX_ZOOM) {
            throw new InvalidMapQueryException(InvalidMapQueryException.Reason.ZOOM);
        }
        return zoom;
    }

    private GridArea limitedTo(long cells) {
        if ((maxColumn - minColumn + 1) * (maxRow - minRow + 1) > cells) {
            throw new InvalidMapQueryException(InvalidMapQueryException.Reason.AREA_TOO_LARGE);
        }
        return this;
    }

    /** Cell width in projected metres, which exceed ground metres away from the equator. */
    public double projectedCellMeters() {
        return WORLD_METERS / (1L << level);
    }

    /** Ground width of the narrowest cell of the area, the one farthest from the equator. */
    public double narrowestCellMeters() {
        double latitude = Math.max(Math.abs(latitude(minRow)), Math.abs(latitude(maxRow + 1)));
        return projectedCellMeters() * Math.cos(Math.toRadians(latitude));
    }

    /** All the cells of the area as a rectangle in degrees. */
    public BoundingBox bounds() {
        return new BoundingBox(longitude(minColumn), latitude(minRow), longitude(maxColumn + 1), latitude(maxRow + 1));
    }

    public BoundingBox cellBounds(long column, long row) {
        return new BoundingBox(longitude(column), latitude(row), longitude(column + 1), latitude(row + 1));
    }

    private static long clamp(double value, long last) {
        return Math.max(0, Math.min(last, (long) value));
    }

    private static double column(double longitude, int level) {
        return (longitude + 180) / 360 * (1L << level);
    }

    private static double row(double latitude, int level) {
        double limited = Math.toRadians(Math.max(-MAX_LATITUDE, Math.min(MAX_LATITUDE, latitude)));
        return (0.5 + Math.log(Math.tan(Math.PI / 4 + limited / 2)) / (2 * Math.PI)) * (1L << level);
    }

    private double longitude(long column) {
        return (double) column / (1L << level) * 360 - 180;
    }

    private double latitude(long row) {
        double y = ((double) row / (1L << level) - 0.5) * 2 * Math.PI;
        return Math.toDegrees(2 * Math.atan(Math.exp(y)) - Math.PI / 2);
    }
}
