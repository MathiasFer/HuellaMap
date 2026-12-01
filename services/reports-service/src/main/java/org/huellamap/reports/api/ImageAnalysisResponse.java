package org.huellamap.reports.api;

import java.util.List;

public record ImageAnalysisResponse(
        String species,
        String ageRange,
        String size,
        String sex,
        List<String> colors,
        String description,
        double confidence,
        boolean humanReviewRequired) {
}
