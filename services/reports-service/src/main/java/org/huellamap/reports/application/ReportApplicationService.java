package org.huellamap.reports.application;

import org.huellamap.reports.api.CloseReportRequest;
import org.huellamap.reports.api.CreateReportRequest;
import org.huellamap.reports.api.ImageAnalysisResponse;
import org.huellamap.reports.api.ReportResponse;
import org.huellamap.reports.api.PublicReportResponse;
import org.huellamap.reports.api.UpdateReportRequest;
import org.huellamap.reports.domain.ClosureReason;
import org.huellamap.reports.domain.ReportStatus;
import org.huellamap.reports.domain.ReportType;
import org.huellamap.reports.domain.Species;
import org.huellamap.reports.application.port.ObjectStorage;
import org.huellamap.reports.external.ExternalPostService;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.huellamap.reports.infrastructure.StoredImage;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.server.ResponseStatusException;

import java.io.IOException;
import java.time.Instant;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import static org.springframework.http.HttpStatus.FORBIDDEN;
import static org.springframework.http.HttpStatus.NOT_FOUND;

@Service
public class ReportApplicationService {
    private static final long MAX_PUBLIC_IMAGE_SECONDS = 900;
    private static final org.slf4j.Logger LOGGER = org.slf4j.LoggerFactory.getLogger(ReportApplicationService.class);

    private final ReportRepository repository;
    private final ObjectStorage storage;
    private final ImageSanitizer imageSanitizer;
    private final ImageAnalysisService imageAnalysis;
    private final AnalysisRateLimiter rateLimiter;
    private final ExternalPostService externalPosts;
    private final long defaultExpirationDays;

    public ReportApplicationService(
            ReportRepository repository,
            ObjectStorage storage,
            ImageSanitizer imageSanitizer,
            ImageAnalysisService imageAnalysis,
            AnalysisRateLimiter rateLimiter,
            ExternalPostService externalPosts,
            @org.springframework.beans.factory.annotation.Value("${huellamap.reports.default-expiration-days:30}")
            long defaultExpirationDays) {
        this.repository = repository;
        this.storage = storage;
        this.imageSanitizer = imageSanitizer;
        this.imageAnalysis = imageAnalysis;
        this.rateLimiter = rateLimiter;
        this.externalPosts = externalPosts;
        this.defaultExpirationDays = defaultExpirationDays;
    }

    public ReportResponse create(Authentication authentication, CreateReportRequest request, MultipartFile upload) {
        boolean hasLocation = request.latitude() != null
                && request.longitude() != null
                && request.locationAccuracyMeters() != null;
        boolean hasPartialLocation = request.latitude() != null
                || request.longitude() != null
                || request.locationAccuracyMeters() != null;
        if (hasPartialLocation && !hasLocation) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    "Provide latitude, longitude, and location accuracy together, or omit all three.");
        }
        if (request.publishImage() && (upload == null || upload.isEmpty())) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Image publication requires an image upload.");
        }
        UUID publisherId = subject(authentication);
        List<String> uploadedKeys = new ArrayList<>();
        List<StoredImage> images = new ArrayList<>();
        if (upload != null && !upload.isEmpty()) {
            SanitizedImage sanitized = sanitize(upload);
            String key = storage.put(sanitized.content(), sanitized.contentType());
            uploadedKeys.add(key);
            images.add(new StoredImage(UUID.randomUUID(), key, sanitized.contentType(), sanitized.content().length,
                    request.publishImage()));
        }
        try {
            return repository.create(publisherId, request, images, resolveValidUntil(request.validUntil()));
        } catch (RuntimeException exception) {
            for (String key : uploadedKeys) {
                try {
                    storage.delete(key);
                } catch (RuntimeException cleanupFailure) {
                    LOGGER.warn("Could not remove staged report image after database failure (key {}).", key, cleanupFailure);
                }
            }
            throw exception;
        }
    }

    public List<PublicReportResponse> search(
            ReportType type,
            Species species,
            String locality,
            Double nearLatitude,
            Double nearLongitude,
            Double radiusMeters,
            int page,
            int size) {
        validatePage(page, size);
        if ((nearLatitude == null) != (nearLongitude == null)) {
            throw new ResponseStatusException(org.springframework.http.HttpStatus.BAD_REQUEST,
                    "Nearby searches require both latitude and longitude.");
        }
        if (nearLatitude == null && radiusMeters != null) {
            throw new ResponseStatusException(org.springframework.http.HttpStatus.BAD_REQUEST,
                    "radiusMeters requires a nearby-search coordinate.");
        }
        if (nearLatitude != null) {
            if (!Double.isFinite(nearLatitude) || !Double.isFinite(nearLongitude)
                    || nearLatitude < -90 || nearLatitude > 90
                    || nearLongitude < -180 || nearLongitude > 180) {
                throw new ResponseStatusException(org.springframework.http.HttpStatus.BAD_REQUEST,
                        "Nearby search coordinates are outside valid latitude/longitude ranges.");
            }
            if (radiusMeters == null) radiusMeters = 5_000.0;
            if (!Double.isFinite(radiusMeters) || radiusMeters < 1 || radiusMeters > 100_000) {
                throw new ResponseStatusException(org.springframework.http.HttpStatus.BAD_REQUEST,
                        "radiusMeters must be between 1 and 100000.");
            }
        }
        return repository.search(type, species, locality, nearLatitude, nearLongitude, radiusMeters, page, size).stream()
                .map(PublicReportResponse::from)
                .toList();
    }

    public List<ReportResponse> mine(Authentication authentication, int page, int size) {
        validatePage(page, size);
        return repository.findByPublisher(subject(authentication), page, size);
    }

    public Object get(UUID reportId, Authentication authentication) {
        ReportResponse report = repository.findById(reportId).orElseThrow(() -> new ResponseStatusException(NOT_FOUND));
        if (isPublic(report.status(), report.validUntil(), Instant.now())) {
            return PublicReportResponse.from(report, externalPosts.info(reportId));
        }
        requireOwnerOrAdmin(report.publisherId(), authentication);
        return report;
    }

    @Transactional
    public ReportResponse update(UUID reportId, Authentication authentication, UpdateReportRequest request) {
        UUID actorId = subject(authentication);
        requireOwnerOrAdmin(reportId, actorId, authentication);
        if (request.latitude() != null ^ request.longitude() != null) {
            throw new ResponseStatusException(org.springframework.http.HttpStatus.BAD_REQUEST,
                    "Latitude and longitude must be updated together.");
        }
        if (Boolean.TRUE.equals(request.clearCoordinates())
                && (request.latitude() != null || request.longitude() != null
                || request.locationAccuracyMeters() != null)) {
            throw new ResponseStatusException(org.springframework.http.HttpStatus.BAD_REQUEST,
                    "clearCoordinates cannot be combined with a new location.");
        }
        if (request.isEmpty()) {
            throw new ResponseStatusException(org.springframework.http.HttpStatus.BAD_REQUEST, "At least one report field must be provided.");
        }
        return repository.update(reportId, actorId, request);
    }

    @Transactional
    public ReportResponse close(UUID reportId, Authentication authentication, CloseReportRequest request) {
        UUID actorId = subject(authentication);
        requireOwnerOrAdmin(reportId, actorId, authentication);
        if (request.reason() == ClosureReason.REMOVED && !isAdmin(authentication)) {
            throw new ResponseStatusException(FORBIDDEN, "Only an administrator can remove a report.");
        }
        return repository.close(reportId, actorId, request.reason(), request.note());
    }

    public ImageContent image(UUID reportId, UUID imageId, Authentication authentication) {
        ReportRepository.ImageObject image = repository.findImage(reportId, imageId)
                .orElseThrow(() -> new ResponseStatusException(NOT_FOUND));
        requireOwnerOrAdmin(image.publisherId(), authentication);
        return new ImageContent(storage.get(image.key()), image.contentType());
    }

    public PublicPhotoAccess publicPhoto(UUID reportId, UUID imageId) {
        ReportRepository.ImageObject image = repository.findImage(reportId, imageId)
                .orElseThrow(() -> new ResponseStatusException(NOT_FOUND));
        Instant now = Instant.now();
        if (!image.publicDisplay() || !isPublic(image.status(), image.validUntil(), now)) {
            throw new ResponseStatusException(NOT_FOUND);
        }
        long seconds = Math.min(MAX_PUBLIC_IMAGE_SECONDS,
                Duration.between(now, image.validUntil()).toSeconds());
        if (seconds < 1) {
            throw new ResponseStatusException(NOT_FOUND);
        }
        PublicPhotoAccess access = storage.signGet(image.key(), Duration.ofSeconds(seconds));
        // Credential resolution can consume time. Never return a signature beyond the deadline.
        if (access.expiresAt().isAfter(image.validUntil()) || !access.expiresAt().isAfter(Instant.now())) {
            throw new ResponseStatusException(NOT_FOUND);
        }
        return access;
    }

    private static boolean isPublic(ReportStatus status, Instant validUntil, Instant now) {
        return status == ReportStatus.PUBLISHED && validUntil.isAfter(now);
    }

    private Instant resolveValidUntil(Instant requested) {
        if (requested != null) {
            return requested;
        }
        if (defaultExpirationDays < 1 || defaultExpirationDays > 3650) {
            throw new IllegalStateException(
                    "huellamap.reports.default-expiration-days must be between 1 and 3650.");
        }
        return Instant.now().plus(Duration.ofDays(defaultExpirationDays));
    }

    public ImageAnalysisResponse analyze(Authentication authentication, MultipartFile upload) {
        UUID caller = subject(authentication);
        return imageAnalysis.analyze(() -> {
            SanitizedImage image = sanitize(upload);
            rateLimiter.check(caller);
            return image;
        });
    }

    private SanitizedImage sanitize(MultipartFile upload) {
        try {
            return imageSanitizer.sanitize(upload.getBytes(), upload.getContentType());
        } catch (IOException exception) {
            throw new ResponseStatusException(org.springframework.http.HttpStatus.BAD_REQUEST, "Could not read the uploaded image.");
        }
    }

    private void requireOwnerOrAdmin(UUID reportId, UUID actorId, Authentication authentication) {
        UUID owner = repository.findPublisherId(reportId).orElseThrow(() -> new ResponseStatusException(NOT_FOUND));
        if (!owner.equals(actorId) && !isAdmin(authentication)) {
            throw new ResponseStatusException(FORBIDDEN, "Only the report owner or an administrator can modify this report.");
        }
    }

    private void requireOwnerOrAdmin(UUID ownerId, Authentication authentication) {
        if (!ownerId.equals(subject(authentication)) && !isAdmin(authentication)) {
            throw new ResponseStatusException(FORBIDDEN, "Only the report owner or an administrator can access this image.");
        }
    }

    private static boolean isAdmin(Authentication authentication) {
        return authentication.getAuthorities().stream()
                .map(GrantedAuthority::getAuthority)
                .anyMatch("ROLE_ADMIN"::equals);
    }

    private static UUID subject(Authentication authentication) {
        if (!(authentication instanceof JwtAuthenticationToken jwtAuthentication)) {
            throw new ResponseStatusException(FORBIDDEN, "A validated HuellaMap access token is required.");
        }
        try {
            return UUID.fromString(jwtAuthentication.getToken().getSubject());
        } catch (IllegalArgumentException exception) {
            throw new ResponseStatusException(FORBIDDEN, "The access token subject must be a UUID.");
        }
    }

    private static void validatePage(int page, int size) {
        if (page < 0 || page > 1_000_000 || size < 1 || size > 50) {
            throw new ResponseStatusException(org.springframework.http.HttpStatus.BAD_REQUEST,
                    "page must be between 0 and 1000000 and size must be between 1 and 50.");
        }
    }

    public record ImageContent(byte[] bytes, String contentType) {}
}
