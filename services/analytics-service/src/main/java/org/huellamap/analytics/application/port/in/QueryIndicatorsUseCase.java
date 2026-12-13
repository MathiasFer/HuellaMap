package org.huellamap.analytics.application.port.in;

import org.huellamap.analytics.domain.indicator.Dimension;
import org.huellamap.analytics.domain.indicator.Granularity;
import org.huellamap.analytics.domain.indicator.IndicatorQuery;
import org.huellamap.analytics.domain.indicator.Indicators.DashboardView;
import org.huellamap.analytics.domain.indicator.Indicators.DistributionView;
import org.huellamap.analytics.domain.indicator.Indicators.Published;
import org.huellamap.analytics.domain.indicator.Indicators.SummaryView;
import org.huellamap.analytics.domain.indicator.Indicators.TrendView;

/**
 * Read side: descriptive indicators of the collected reports, always after the privacy policy.
 * Each result is read from one consistent snapshot.
 */
public interface QueryIndicatorsUseCase {

    Published<SummaryView> summary(IndicatorQuery query);

    Published<DistributionView> distribution(IndicatorQuery query, Dimension dimension);

    Published<TrendView> trend(IndicatorQuery query, Granularity granularity);

    Published<DashboardView> dashboard(IndicatorQuery query, Granularity granularity);
}
