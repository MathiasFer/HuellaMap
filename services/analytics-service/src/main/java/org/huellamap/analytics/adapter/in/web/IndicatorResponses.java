package org.huellamap.analytics.adapter.in.web;

import io.swagger.v3.oas.annotations.media.Schema;
import org.huellamap.analytics.domain.indicator.IndicatorQuery;
import org.huellamap.analytics.domain.indicator.Indicators;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.function.Function;

/** HTTP representation of the indicators. Field names are a public contract (see OpenAPI). */
public final class IndicatorResponses {
    /** Shown with every figure, as HM-40 requires. User-facing text is Spanish. */
    public static final String NOTICE = "Las cifras describen los reportes registrados en HuellaMap. No son estadísticas "
            + "completas de abandono ni de pérdida de mascotas y no establecen relaciones causales. Los cierres como "
            + "'reencontrado' o 'adoptado' los declara quien publicó el reporte y HuellaMap no los verifica. "
            + "Los reportes conocidos solo por eventos de esquema 1 no tienen localidad, sexo, tamaño, edad ni vigencia, "
            + "aparecen como UNKNOWN y no aportan tiempos de resolución ni cambios de categoría: esos datos dependen de "
            + "eventos de esquema 2. Revisa dataStatus: indica si la historia está completa y si hay eventos pendientes "
            + "de reparación. Por privacidad, las cifras de menos reportes que privacy.minimumGroupSize se omiten.";

    private IndicatorResponses() {
    }

    @Schema(description = "Envelope of every indicator response. When privacy.suppressed is true, data is null.")
    public record IndicatorResponse<T>(
            @Schema(description = "Alcance e interpretación de las cifras.") String notice,
            AppliedFilters filters,
            Instant generatedAt,
            PrivacyData privacy,
            DataStatus dataStatus,
            @Schema(nullable = true) T data) {

        static <D, T> IndicatorResponse<T> of(Indicators.Published<D> published, IndicatorQuery query, ZoneId zone,
                                             Instant generatedAt, Function<D, T> mapper) {
            return new IndicatorResponse<>(NOTICE, AppliedFilters.of(query, zone), generatedAt,
                    PrivacyData.of(published.privacy()), DataStatus.of(published.dataQuality()),
                    published.data() == null ? null : mapper.apply(published.data()));
        }
    }

    @Schema(description = "Filters the figures were computed with. The cohort is the reports created in the whole "
            + "months from 'from' to 'to' (calendar days in timeZone).")
    public record AppliedFilters(LocalDate from, LocalDate to, String timeZone, String type, String species,
                                 String locality) {
        static AppliedFilters of(IndicatorQuery query, ZoneId zone) {
            return new AppliedFilters(query.from(), query.to(), zone.getId(),
                    query.type() == null ? null : query.type().name(),
                    query.species() == null ? null : query.species().name(), query.locality());
        }
    }

    @Schema(description = "Privacy protection applied to this response, for every role. suppressed: the cohort, or "
            + "a month of it, or its difference with a broader query, has fewer reports than minimumGroupSize; nothing "
            + "is returned and the size is not disclosed. withheldValues: counts returned as null because they describe "
            + "between 1 and minimumGroupSize - 1 reports, or because they would let one be recovered by subtraction.")
    public record PrivacyData(boolean suppressed, int minimumGroupSize, int withheldValues) {
        static PrivacyData of(Indicators.Privacy privacy) {
            return new PrivacyData(privacy.suppressed(), privacy.minimumGroupSize(), privacy.withheldValues());
        }
    }

    @Schema(description = "Completeness of the projection, independent of the filters. complete is true only when "
            + "the history was projected from the beginning and no event is pending repair.")
    public record DataStatus(
            boolean complete,
            @Schema(description = "Historical coverage: every partition was projected from offset 0.")
            boolean historyFromBeginning,
            @Schema(description = "Current integrity: no quarantined event is waiting for repair.")
            boolean currentIntegrity,
            long openQuarantine,
            @Schema(description = "Reports known only from schema 1 events.") long minimalDataReports,
            @Schema(description = "Mensajes en español sobre las limitaciones vigentes.") List<String> warnings) {

        static DataStatus of(Indicators.DataQuality quality) {
            List<String> warnings = new ArrayList<>();
            if (!quality.historyFromBeginning()) {
                warnings.add("La historia no está completa: la proyección no empezó en el primer evento de cada "
                        + "partición, así que pueden faltar reportes antiguos.");
            }
            if (quality.openQuarantine() > 0) {
                warnings.add("Hay " + quality.openQuarantine() + " eventos rechazados pendientes de reparación; "
                        + "las cifras pueden omitir reportes o cambios.");
            }
            if (quality.minimalDataReports() > 0) {
                warnings.add(quality.minimalDataReports() + " reportes solo tienen datos de esquema 1: sin "
                        + "localidad, sexo, tamaño, edad ni vigencia, y sin tiempos de resolución.");
            }
            if (quality.unclassifiedReports() > 0) {
                warnings.add(quality.unclassifiedReports() + " reportes solo se conocen por su cierre y no están "
                        + "en ninguna cohorte.");
            }
            return new DataStatus(quality.complete(), quality.historyFromBeginning(), quality.currentIntegrity(),
                    quality.openQuarantine(), quality.minimalDataReports(), List.copyOf(warnings));
        }
    }

    @Schema(description = "Report counts of the cohort. Reports removed by moderation are excluded from totalReports "
            + "and every rate, and reported apart. A null count was withheld for privacy.")
    public record SummaryData(
            @Schema(description = "Reports created in the range that match the filters, excluding removed ones.")
            long totalReports,
            StatusBreakdown status,
            @Schema(description = "Closed reports by the reason declared by the publisher: REUNITED, ADOPTED, EXPIRED "
                    + "or UNKNOWN (the event did not state it).")
            Map<String, Long> closuresByReason,
            @Schema(description = "Reports of the same selection removed by an administrator.", nullable = true)
            Long removedByModeration,
            DeclaredResolution declaredResolution,
            ResolutionTimeData resolutionTime,
            DataQualityData dataQuality) {

        static SummaryData from(Indicators.SummaryView summary, Indicators.DataQuality quality) {
            Indicators.StatusView status = summary.status();
            Indicators.ResolutionView time = summary.resolutionTime();
            return new SummaryData(summary.total(),
                    new StatusBreakdown(status.active(), status.expiredWithoutClosure(), status.validityUnknown(),
                            status.closed()),
                    summary.closuresByReason(), summary.removedByModeration(),
                    new DeclaredResolution(summary.declaredResolutions(), summary.declaredResolutionRate()),
                    new ResolutionTimeData(time.sampleSize(), time.resolutionsWithoutTime(), time.minimumSample(),
                            time.medianHours(), time.p90Hours()),
                    DataQualityData.from(quality));
        }
    }

    @Schema(description = "Where the cohort's reports are now. The published values add up to totalReports.")
    public record StatusBreakdown(
            @Schema(description = "Published and still within their validity date.", nullable = true) Long active,
            @Schema(description = "Published but past their validity date; the publisher never closed them. "
                    + "Says nothing about what happened to the animal.", nullable = true) Long expiredWithoutClosure,
            @Schema(description = "Published, known only from schema 1 events without a validity date.",
                    nullable = true) Long validityUnknown,
            @Schema(nullable = true) Long closed) {
    }

    @Schema(description = "Closures declared as REUNITED or ADOPTED. Not a verified recovery: a closed report "
            + "is not the same as a found pet.")
    public record DeclaredResolution(
            @Schema(nullable = true) Long count,
            @Schema(description = "count / totalReports, between 0 and 1; null when withheld.", nullable = true)
            Double rate) {
    }

    @Schema(description = "Hours from creation to a declared resolution, over resolutions with a reliable closure "
            + "time (schema 2 only). Median and p90 are null below minimumSample.")
    public record ResolutionTimeData(@Schema(nullable = true) Long sampleSize,
                                     @Schema(nullable = true) Long resolutionsWithoutTime, int minimumSample,
                                     @Schema(nullable = true) Double medianHours,
                                     @Schema(nullable = true) Double p90Hours) {
    }

    @Schema(description = "Completeness of the projection, independent of the filters.")
    public record DataQualityData(
            @Schema(description = "Reports classified from schema 2 snapshots.") long fullDataReports,
            @Schema(description = "Reports known only from schema 1 events: no locality, sex, size or age.")
            long minimalDataReports,
            @Schema(description = "Reports known only from a closure; excluded from every cohort.")
            long unclassifiedReports,
            @Schema(description = "Rejected events waiting for repair or discard.") long openQuarantine,
            @Schema(description = "True only if every partition was projected from offset 0. Otherwise older "
                    + "history is missing unless Reports republishes snapshots.") boolean historyFromBeginning,
            @Schema(description = "True when no event is waiting for repair.") boolean currentIntegrity,
            Instant lastEventProcessedAt,
            List<PartitionData> partitions) {

        static DataQualityData from(Indicators.DataQuality quality) {
            return new DataQualityData(quality.fullDataReports(), quality.minimalDataReports(),
                    quality.unclassifiedReports(), quality.openQuarantine(), quality.historyFromBeginning(),
                    quality.currentIntegrity(), quality.lastEventProcessedAt(),
                    quality.coverage().stream().map(c -> new PartitionData(c.partition(), c.firstOffset(),
                            c.lastOffset(), c.fromBeginning())).toList());
        }
    }

    public record PartitionData(int partition, long firstOffset, long lastOffset, boolean fromBeginning) {
    }

    @Schema(description = "Share of the cohort per value. UNKNOWN holds reports whose events did not carry the "
            + "value; OTHER_LOCALITIES merges localities below the minimum group size, which are never named. "
            + "For CLOSURE_REASON the total is the number of closed reports. Withheld counts are null.")
    public record DistributionData(String dimension, @Schema(nullable = true) Long total, List<BucketData> buckets) {
        static DistributionData from(Indicators.DistributionView distribution) {
            return new DistributionData(distribution.dimension().name(), distribution.total(),
                    distribution.buckets().stream()
                            .map(b -> new BucketData(b.key(), b.count(), b.percentage())).toList());
        }
    }

    public record BucketData(String key, @Schema(nullable = true) Long count,
                             @Schema(description = "0 to 100, one decimal.", nullable = true) Double percentage) {
    }

    @Schema(description = "Counts per period. created: reports of the cohort created in the period. "
            + "declaredResolutions: declared reunions and adoptions of the cohort whose closure time falls in the "
            + "period; those without a reliable time are counted in resolutionsWithoutTime. Withheld counts are null.")
    public record TrendData(String granularity, List<TrendPointData> points,
                            @Schema(nullable = true) Long resolutionsWithoutTime) {
        static TrendData from(Indicators.TrendView trend) {
            return new TrendData(trend.granularity().name(), trend.points().stream()
                    .map(p -> new TrendPointData(p.periodStart(), p.created(), p.declaredResolutions())).toList(),
                    trend.resolutionsWithoutTime());
        }
    }

    public record TrendPointData(LocalDate periodStart, @Schema(nullable = true) Long created,
                                 @Schema(nullable = true) Long declaredResolutions) {
    }

    @Schema(description = "Summary, distributions by TYPE, SPECIES, STATUS and LOCALITY, and trend, read from one "
            + "consistent snapshot.")
    public record DashboardData(SummaryData summary, List<DistributionData> distributions, TrendData trend) {
        static DashboardData from(Indicators.DashboardView dashboard, Indicators.DataQuality quality) {
            return new DashboardData(SummaryData.from(dashboard.summary(), quality),
                    dashboard.distributions().stream().map(DistributionData::from).toList(),
                    TrendData.from(dashboard.trend()));
        }
    }
}
