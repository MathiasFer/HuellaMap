package org.huellamap.reports.application.port;

import org.huellamap.reports.api.ImageAnalysisResponse;
import org.huellamap.reports.application.SanitizedImage;

import java.time.Duration;

public interface ImageAnalysisProvider {
    boolean available();
    ImageAnalysisResponse analyze(SanitizedImage image, Duration timeout);
}
