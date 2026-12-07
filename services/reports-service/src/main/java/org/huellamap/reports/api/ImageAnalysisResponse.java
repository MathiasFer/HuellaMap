package org.huellamap.reports.api;

import java.util.List;

public record ImageAnalysisResponse(
        boolean animalPresent,
        String species,
        String ageRange,
        String breed,
        String size,
        String sex,
        List<String> colors,
        String description,
        double confidence,
        boolean humanReviewRequired) {
}
