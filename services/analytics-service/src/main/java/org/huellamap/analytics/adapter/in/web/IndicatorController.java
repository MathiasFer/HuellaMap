package org.huellamap.analytics.adapter.in.web;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.media.Schema;
import io.swagger.v3.oas.annotations.security.SecurityRequirement;
import io.swagger.v3.oas.annotations.tags.Tag;
import org.huellamap.analytics.adapter.in.web.IndicatorResponses.DashboardData;
import org.huellamap.analytics.adapter.in.web.IndicatorResponses.DistributionData;
import org.huellamap.analytics.adapter.in.web.IndicatorResponses.IndicatorResponse;
import org.huellamap.analytics.adapter.in.web.IndicatorResponses.SummaryData;
import org.huellamap.analytics.adapter.in.web.IndicatorResponses.TrendData;
import org.huellamap.analytics.application.port.in.QueryIndicatorsUseCase;
import org.huellamap.analytics.domain.ReportType;
import org.huellamap.analytics.domain.Species;
import org.huellamap.analytics.domain.indicator.Dimension;
import org.huellamap.analytics.domain.indicator.Granularity;
import org.huellamap.analytics.domain.indicator.IndicatorQuery;
import org.huellamap.analytics.domain.indicator.InvalidIndicatorQueryException;
import org.springframework.format.annotation.DateTimeFormat;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.Clock;
import java.time.LocalDate;
import java.time.YearMonth;
import java.time.ZoneId;

@RestController
@RequestMapping("/api/analytics/reports")
@Tag(name = "Indicators", description = "Descriptive indicators of the reports collected by HuellaMap. "
        + "Requires role USER, ORGANIZATION or ADMIN. The same privacy protection applies to every role.")
@SecurityRequirement(name = "bearer")
@ApiErrors.Common
public class IndicatorController {
    /** Default window: the current month and the two before it. */
    static final int DEFAULT_MONTHS = 3;

    private final QueryIndicatorsUseCase indicators;
    private final Clock clock;
    private final ZoneId zone;

    public IndicatorController(QueryIndicatorsUseCase indicators, Clock clock, ZoneId zone) {
        this.indicators = indicators;
        this.clock = clock;
        this.zone = zone;
    }

    @GetMapping("/summary")
    @Operation(summary = "Totals, status, declared resolutions, resolution time and data quality of the cohort")
    public IndicatorResponse<SummaryData> summary(
            @Parameter(description = "First day of a month (default: two months before the current one).")
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate from,
            @Parameter(description = "Last day of a month (default: end of the current month).")
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate to,
            @Parameter(schema = @Schema(implementation = ReportType.class)) @RequestParam(required = false) String type,
            @Parameter(schema = @Schema(implementation = Species.class)) @RequestParam(required = false) String species,
            @Parameter(description = "Exact locality, case and accent insensitive.")
            @RequestParam(required = false) String locality) {
        IndicatorQuery query = query(from, to, type, species, locality);
        var published = indicators.summary(query);
        return IndicatorResponse.of(published, query, zone, clock.instant(),
                summary -> SummaryData.from(summary, published.dataQuality()));
    }

    @GetMapping("/distribution")
    @Operation(summary = "Share of the cohort per value of one attribute")
    public IndicatorResponse<DistributionData> distribution(
            @RequestParam Dimension dimension,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate from,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate to,
            @Parameter(schema = @Schema(implementation = ReportType.class)) @RequestParam(required = false) String type,
            @Parameter(schema = @Schema(implementation = Species.class)) @RequestParam(required = false) String species,
            @RequestParam(required = false) String locality) {
        IndicatorQuery query = query(from, to, type, species, locality);
        return IndicatorResponse.of(indicators.distribution(query, dimension), query, zone, clock.instant(),
                DistributionData::from);
    }

    @GetMapping("/trend")
    @Operation(summary = "Reports created and declared resolutions per day, week (ISO, from Monday) or month")
    public IndicatorResponse<TrendData> trend(
            @RequestParam(defaultValue = "WEEK") Granularity granularity,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate from,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate to,
            @Parameter(schema = @Schema(implementation = ReportType.class)) @RequestParam(required = false) String type,
            @Parameter(schema = @Schema(implementation = Species.class)) @RequestParam(required = false) String species,
            @RequestParam(required = false) String locality) {
        IndicatorQuery query = query(from, to, type, species, locality);
        return IndicatorResponse.of(indicators.trend(query, granularity), query, zone, clock.instant(), TrendData::from);
    }

    @GetMapping("/dashboard")
    @Operation(summary = "Everything a dashboard needs in one consistent response")
    public IndicatorResponse<DashboardData> dashboard(
            @RequestParam(defaultValue = "WEEK") Granularity granularity,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate from,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate to,
            @Parameter(schema = @Schema(implementation = ReportType.class)) @RequestParam(required = false) String type,
            @Parameter(schema = @Schema(implementation = Species.class)) @RequestParam(required = false) String species,
            @RequestParam(required = false) String locality) {
        IndicatorQuery query = query(from, to, type, species, locality);
        var published = indicators.dashboard(query, granularity);
        return IndicatorResponse.of(published, query, zone, clock.instant(),
                dashboard -> DashboardData.from(dashboard, published.dataQuality()));
    }

    private IndicatorQuery query(LocalDate from, LocalDate to, String type, String species, String locality) {
        YearMonth current = YearMonth.now(clock.withZone(zone));
        LocalDate end = to != null ? to : current.atEndOfMonth();
        LocalDate start = from != null ? from : YearMonth.from(end).minusMonths(DEFAULT_MONTHS - 1L).atDay(1);
        return new IndicatorQuery(start, end, filter(ReportType.class, type), filter(Species.class, species),
                notBlank(locality));
    }

    /** Absent means "all"; present but empty, repeated or unknown is an error, never "all". */
    private static <E extends Enum<E>> E filter(Class<E> type, String value) {
        if (value == null) {
            return null;
        }
        try {
            return Enum.valueOf(type, value.strip());
        } catch (IllegalArgumentException invalid) {
            throw new InvalidIndicatorQueryException(InvalidIndicatorQueryException.Reason.INVALID_FILTER,
                    "Unknown or empty filter value.");
        }
    }

    private static String notBlank(String value) {
        if (value != null && value.isBlank()) {
            throw new InvalidIndicatorQueryException(InvalidIndicatorQueryException.Reason.INVALID_FILTER,
                    "Empty locality.");
        }
        return value;
    }
}
