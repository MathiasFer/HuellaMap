package org.huellamap.organizations.application;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import static org.assertj.core.api.Assertions.assertThat;

class OutputSafetyTest {
    @ParameterizedTest
    @ValueSource(strings = {"Quito, llamar 099 123 4567", "+593 (2) 250-1234", "ana@example.com", "www.example.com", "https://example.com"})
    void leavesOutShortTextsWithContactData(String text) {
        assertThat(ExportService.safe(text)).isNull();
    }

    @ParameterizedTest
    @ValueSource(strings = {"Mediano", "2 a 3 años", "Av. 10 de Agosto N34-120", "Vía a la costa km 12"})
    void keepsOrdinaryTexts(String text) {
        assertThat(ExportService.safe(text)).isEqualTo(text);
    }

    @Test
    void neutralizesFormulas() {
        assertThat(ExportService.cell("=1+1")).isEqualTo("'=1+1");
        assertThat(ExportService.cell("@SUM(A1)")).isEqualTo("'@SUM(A1)");
        assertThat(ExportService.cell("Quito")).isEqualTo("Quito");
        assertThat(ExportService.cell(null)).isNull();
    }

    @Test
    void theSignatureDependsOnTheSecretTheTimeAndTheBody() {
        String signature = WebhookService.sign("one", 10, "{}");
        assertThat(signature).matches("t=10,v1=[0-9a-f]{64}").isEqualTo(WebhookService.sign("one", 10, "{}"));
        assertThat(WebhookService.sign("two", 10, "{}")).isNotEqualTo(signature);
        assertThat(WebhookService.sign("one", 11, "{}").substring(5)).isNotEqualTo(signature.substring(5));
        assertThat(WebhookService.sign("one", 10, "{ }")).isNotEqualTo(signature);
    }
}
