package org.huellamap.reports.domain;

public final class ReportLocation {
    private ReportLocation() {}

    public static Double approximateCoordinate(Double coordinate) {
        return coordinate == null ? null : Math.round(coordinate * 1000.0) / 1000.0;
    }
}
