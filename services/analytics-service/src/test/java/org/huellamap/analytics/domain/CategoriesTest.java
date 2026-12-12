package org.huellamap.analytics.domain;

import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import static org.assertj.core.api.Assertions.assertThat;

class CategoriesTest {

    @ParameterizedTest
    @CsvSource(nullValues = "NULL", value = {
            "Mediano, MEDIUM", "mediana, MEDIUM", "Ej. mediano, MEDIUM", "PEQUEÑO, SMALL", "chica, SMALL",
            "Grande, LARGE", "'mediano o grande', OTHER", "llamar al 0999999999, OTHER", "'   ', NULL"})
    void freeTextSizeBecomesACategoryAndNeverKeepsTheText(String text, SizeCategory expected) {
        assertThat(SizeCategory.fromText(text)).isEqualTo(expected);
    }

    @ParameterizedTest
    @CsvSource(nullValues = "NULL", value = {
            "Cachorro, YOUNG", "Adulto, ADULT", "adulta, ADULT", "Joven, JUVENILE", "anciano, SENIOR",
            "3 años, OTHER", "NULL, NULL"})
    void freeTextAgeBecomesACategory(String text, AgeCategory expected) {
        assertThat(AgeCategory.fromText(text)).isEqualTo(expected);
    }

    @ParameterizedTest
    @CsvSource({"'  Iñaquito ', iñaquito, inaquito", "'La   Mariscal', La Mariscal, la mariscal"})
    void localitiesAreCleanedAndComparedWithoutCaseOrAccents(String raw, String clean, String key) {
        assertThat(TextFolding.clean(raw)).isEqualToIgnoringCase(clean);
        assertThat(TextFolding.fold(raw)).isEqualTo(key);
    }
}
