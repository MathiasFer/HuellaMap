package org.huellamap.organizations.application;

import org.huellamap.organizations.domain.Refusal;
import org.huellamap.organizations.domain.RowError;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import java.nio.charset.StandardCharsets;
import java.time.ZoneId;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class BatchFileTest {
    private static final ZoneId ZONE = ZoneId.of("America/Guayaquil");
    private static final String HEADER = "type,species,sex,size,ageRange,colors,description,latitude,longitude,locationAccuracyMeters,validUntil\n";
    private static final String GOOD = "LOST,DOG,MALE,Mediano,Adulto,café|blanco,Perro con collar,-0.18,-78.48,100,2099-12-31\n";

    private static BatchFile read(String text) {
        return BatchFile.read(text.getBytes(StandardCharsets.UTF_8), ZONE);
    }

    @Test
    void numbersRowsLikeASpreadsheetAndKeepsTheValidOnes() {
        BatchFile file = read("\uFEFF" + HEADER + GOOD + "\n" + GOOD.replace("DOG", "HAMSTER") + GOOD);

        assertThat(file.valid().keySet()).containsExactly(2, 5);
        assertThat(file.invalid()).containsOnlyKeys(4);
        assertThat(file.invalid().get(4)).containsExactly(new RowError("species", "NOT_ALLOWED"));
        assertThat(file.valid().get(2).colors()).containsExactly("café", "blanco");
        assertThat(file.valid().get(2).validUntil()).isEqualTo("2100-01-01T05:00:00Z");
    }

    @Test
    void acceptsSemicolonsAndLineBreaksInsideQuotes() {
        BatchFile file = read("type;species;sex;size;ageRange;colors;description\nfound;cat;unknown;Pequeño;Cachorro;negro;\"Una línea\ny otra; más\"\n");
        assertThat(file.valid().get(2).description()).isEqualTo("Una línea\ny otra; más");
    }

    @ParameterizedTest
    @CsvSource(delimiter = ';', value = {
            "LOST,DOG,MALE,,Adulto,café,Texto,,,,;size;REQUIRED",
            "LOST,DOG,MALE,Mediano,Adulto,a|b|c|d|e|f,Texto,,,,;colors;NOT_ALLOWED",
            "LOST,DOG,MALE,Mediano,Adulto,café,Texto,-0.18,,,;latitude;LOCATION_INCOMPLETE",
            "LOST,DOG,MALE,Mediano,Adulto,café,Texto,91,-78,100,;latitude;OUT_OF_RANGE",
            "LOST,DOG,MALE,Mediano,Adulto,café,Texto,NaN,-78,100,;latitude;OUT_OF_RANGE",
            "LOST,DOG,MALE,Mediano,Adulto,café,Texto,norte,-78,100,;latitude;NOT_A_NUMBER",
            "LOST,DOG,MALE,Mediano,Adulto,café,Texto,,,,2020-01-01;validUntil;IN_THE_PAST",
            "LOST,DOG,MALE,Mediano,Adulto,café,Texto,,,,mañana;validUntil;NOT_A_DATE",
            "LOST,DOG,MALE,Mediano,Adulto,café,Texto;;COLUMN_COUNT"})
    void explainsEachWrongRow(String row, String field, String code) {
        assertThat(read(HEADER + row + "\n").invalid().get(2)).containsExactly(new RowError(field, code));
    }

    @Test
    void refusesWholeFilesThatAreNotTheTemplate() {
        assertRefused("", Refusal.Code.FILE_EMPTY);
        assertRefused(HEADER, Refusal.Code.FILE_EMPTY);
        assertRefused(HEADER.replace("sex,", ""), Refusal.Code.FILE_HEADER);
        assertRefused("telefono," + HEADER, Refusal.Code.FILE_HEADER);
        assertRefused("type," + HEADER, Refusal.Code.FILE_HEADER);
        assertRefused(HEADER + GOOD.repeat(501), Refusal.Code.FILE_TOO_MANY_ROWS);
        assertRefused(HEADER + "LOST,\"DOG", Refusal.Code.FILE_FORMAT);
        assertThatThrownBy(() -> BatchFile.read("café".getBytes(StandardCharsets.ISO_8859_1), ZONE))
                .hasMessage(Refusal.Code.FILE_ENCODING.name());
        assertThat(read(HEADER + GOOD.repeat(500)).valid()).hasSize(500);
    }

    private static void assertRefused(String text, Refusal.Code code) {
        assertThatThrownBy(() -> read(text)).as(code.name()).isInstanceOf(Refusal.class).hasMessage(code.name());
    }
}
