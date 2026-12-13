package org.huellamap.reports.api;

import jakarta.validation.Valid;
import org.huellamap.reports.application.ReportApplicationService;
import org.huellamap.reports.application.PublicPhotoAccess;
import org.huellamap.reports.application.ReportApplicationService.ImageContent;
import org.huellamap.reports.domain.ReportType;
import org.huellamap.reports.domain.Species;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RequestPart;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.server.ResponseStatusException;

import java.util.List;
import java.util.Map;
import java.util.UUID;

@RestController
@RequestMapping("/api/reports")
public class ReportController {
    private final ReportApplicationService reports;

    public ReportController(ReportApplicationService reports) {
        this.reports = reports;
    }

    @PostMapping(consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public ResponseEntity<ReportResponse> create(
            Authentication authentication,
            @Valid @RequestPart("report") CreateReportRequest request,
            @RequestPart(value = "image", required = false) MultipartFile image) {
        return ResponseEntity.status(201).body(reports.create(authentication, request, image));
    }

    @GetMapping
    public List<PublicReportResponse> search(
            @RequestParam(required = false) ReportType type,
            @RequestParam(required = false) Species species,
            @RequestParam(required = false) String locality,
            @RequestParam(required = false) Double nearLatitude,
            @RequestParam(required = false) Double nearLongitude,
            @RequestParam(required = false) Double radiusMeters,
            @RequestParam(defaultValue = "0") int page,
            @RequestParam(defaultValue = "20") int size) {
        return reports.search(type, species, locality, nearLatitude, nearLongitude, radiusMeters, page, size);
    }

    @GetMapping("/mine")
    @PreAuthorize("isAuthenticated()")
    public List<ReportResponse> mine(
            Authentication authentication,
            @RequestParam(defaultValue = "0") int page,
            @RequestParam(defaultValue = "20") int size) {
        return reports.mine(authentication, page, size);
    }

    @GetMapping("/{reportId}")
    public Object get(@PathVariable UUID reportId, Authentication authentication) {
        return reports.get(reportId, authentication);
    }

    @PatchMapping(path = "/{reportId}", consumes = MediaType.APPLICATION_JSON_VALUE)
    @PreAuthorize("isAuthenticated()")
    public ReportResponse update(
            @PathVariable UUID reportId,
            Authentication authentication,
            @Valid @RequestBody UpdateReportRequest request) {
        return reports.update(reportId, authentication, request);
    }

    @PostMapping(path = "/{reportId}/close", consumes = MediaType.APPLICATION_JSON_VALUE)
    @PreAuthorize("isAuthenticated()")
    public ReportResponse close(
            @PathVariable UUID reportId,
            Authentication authentication,
            @Valid @RequestBody CloseReportRequest request) {
        return reports.close(reportId, authentication, request);
    }

    @GetMapping("/{reportId}/images/{imageId}/public-url")
    public ResponseEntity<PublicPhotoAccess> publicPhoto(
            @PathVariable UUID reportId, @PathVariable UUID imageId,
            @RequestParam Map<String, String> query) {
        if (!query.isEmpty()) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Public image access accepts no query parameters.");
        }
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
                .body(reports.publicPhoto(reportId, imageId));
    }

    @GetMapping("/{reportId}/images/{imageId}")
    @PreAuthorize("isAuthenticated()")
    public ResponseEntity<byte[]> image(
            @PathVariable UUID reportId,
            @PathVariable UUID imageId,
            Authentication authentication) {
        ImageContent image = reports.image(reportId, imageId, authentication);
        return ResponseEntity.ok()
                .contentType(MediaType.parseMediaType(image.contentType()))
                .cacheControl(CacheControl.noStore())
                .header(HttpHeaders.CONTENT_DISPOSITION, "inline")
                .header("X-Content-Type-Options", "nosniff")
                .body(image.bytes());
    }

    @PostMapping(path = "/analyze-image", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    @PreAuthorize("isAuthenticated()")
    public ImageAnalysisResponse analyze(
            Authentication authentication,
            @RequestPart("image") MultipartFile image) {
        return reports.analyze(authentication, image);
    }
}
