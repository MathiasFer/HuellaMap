package org.huellamap.map.domain;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;

/** Withholds every geographic aggregate about fewer than {@code minimumReports} reports. */
public record DensityPolicy(int minimumReports) {
    public static final int FLOOR = 5;
    public static final int TOP_AREAS = 5;

    public DensityPolicy {
        if (minimumReports < FLOOR) {
            throw new IllegalArgumentException("Geographic aggregates need at least " + FLOOR + " reports.");
        }
    }

    public List<CellCount> publishable(List<CellCount> cells) {
        return cells.stream().filter(cell -> cell.count() >= minimumReports).toList();
    }

    /**
     * The densest cells, skipping those next to one already chosen: a single hotspot spreads over
     * several cells and would otherwise fill the whole ranking.
     */
    public List<CellCount> top(List<CellCount> cells) {
        List<CellCount> ranked = publishable(cells).stream()
                .sorted(Comparator.comparingLong(CellCount::count).reversed()
                        .thenComparing(CellCount::row).thenComparing(CellCount::column))
                .toList();
        List<CellCount> chosen = new ArrayList<>();
        for (CellCount cell : ranked) {
            if (chosen.size() < TOP_AREAS && chosen.stream().noneMatch(cell::touches)) {
                chosen.add(cell);
            }
        }
        return List.copyOf(chosen);
    }

    /** @param locality the most frequent locality among the reports of the cell, if any */
    public record CellCount(long column, long row, long count, String locality) {
        boolean touches(CellCount other) {
            return Math.abs(column - other.column) <= 1 && Math.abs(row - other.row) <= 1;
        }
    }
}
