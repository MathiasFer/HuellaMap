package org.huellamap.organizations.application;

import org.apache.commons.csv.CSVFormat;
import org.apache.commons.csv.CSVParser;
import org.apache.commons.csv.CSVRecord;
import org.huellamap.organizations.domain.Refusal;
import org.huellamap.organizations.domain.Refusal.Code;
import org.huellamap.organizations.domain.ReportRow;
import org.huellamap.organizations.domain.RowError;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.time.Instant;
import java.time.ZoneId;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.SortedMap;
import java.util.TreeMap;

/** Reads the CSV of a batch. The number of a row is the one that a spreadsheet shows: the header is 1. */
public record BatchFile(SortedMap<Integer, ReportRow> valid, SortedMap<Integer, List<RowError>> invalid) {
    public static final int MAX_ROWS = 500;
    private static final List<String> REQUIRED = List.of("type", "species", "sex", "size", "ageRange", "colors", "description");
    private static final List<String> OPTIONAL = List.of("breed", "locality", "latitude", "longitude",
            "locationAccuracyMeters", "validUntil");

    public static BatchFile read(byte[] content, ZoneId zone) {
        String text;
        try {
            text = StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(content)).toString();
        } catch (CharacterCodingException exception) {
            throw new Refusal(Code.FILE_ENCODING);
        }
        if (text.startsWith("\uFEFF")) {
            text = text.substring(1);
        }
        String header = text.lines().findFirst().orElseThrow(() -> new Refusal(Code.FILE_EMPTY));
        CSVFormat format = CSVFormat.RFC4180.builder().setDelimiter(header.contains(";") ? ';' : ',')
                .setHeader().setSkipHeaderRecord(true).setIgnoreEmptyLines(false).setTrim(true).build();
        SortedMap<Integer, ReportRow> valid = new TreeMap<>();
        SortedMap<Integer, List<RowError>> invalid = new TreeMap<>();
        try (CSVParser parser = CSVParser.parse(text, format)) {
            // An unknown column is refused: it could be a name or a phone that someone expects to be published.
            Set<String> columns = new HashSet<>(parser.getHeaderNames());
            List<String> known = new ArrayList<>(REQUIRED);
            known.addAll(OPTIONAL);
            if (columns.size() != parser.getHeaderNames().size() || !columns.containsAll(REQUIRED) || !known.containsAll(columns)) {
                throw new Refusal(Code.FILE_HEADER);
            }
            int number = 1;
            for (CSVRecord line : parser) {
                number++;
                if (line.stream().allMatch(String::isBlank)) {
                    continue;
                }
                if (valid.size() + invalid.size() == MAX_ROWS) {
                    throw new Refusal(Code.FILE_TOO_MANY_ROWS);
                }
                if (!line.isConsistent()) {
                    invalid.put(number, List.of(new RowError(null, "COLUMN_COUNT")));
                    continue;
                }
                Fields fields = new Fields(line.toMap());
                ReportRow row = fields.row(zone);
                if (fields.errors.isEmpty()) {
                    valid.put(number, row);
                } else {
                    invalid.put(number, List.copyOf(fields.errors));
                }
            }
        } catch (IOException | UncheckedIOException | IllegalStateException | IllegalArgumentException exception) {
            throw new Refusal(Code.FILE_FORMAT);
        }
        if (valid.isEmpty() && invalid.isEmpty()) {
            throw new Refusal(Code.FILE_EMPTY);
        }
        return new BatchFile(valid, invalid);
    }

    private static final class Fields {
        private final Map<String, String> values;
        private final List<RowError> errors = new ArrayList<>();

        private Fields(Map<String, String> values) {
            this.values = values;
        }

        private ReportRow row(ZoneId zone) {
            Double latitude = number("latitude", 90, -90);
            Double longitude = number("longitude", 180, -180);
            Double accuracy = number("locationAccuracyMeters", 100_000, 0);
            boolean all = has("latitude") && has("longitude") && has("locationAccuracyMeters");
            if (!all && (has("latitude") || has("longitude") || has("locationAccuracyMeters"))) {
                error("latitude", "LOCATION_INCOMPLETE");
            }
            return new ReportRow(choice("type", ReportRow.Type.class), choice("species", ReportRow.Species.class),
                    choice("sex", ReportRow.Sex.class), text("size", 80, true), text("ageRange", 80, true),
                    text("breed", 80, false), colors(), text("description", 2000, true), text("locality", 100, false),
                    latitude, longitude, accuracy, lastDay(zone));
        }

        private boolean has(String field) {
            String value = values.get(field);
            return value != null && !value.isBlank();
        }

        private void error(String field, String code) {
            errors.add(new RowError(field, code));
        }

        private String text(String field, int longest, boolean required) {
            if (!has(field)) {
                if (required) {
                    error(field, "REQUIRED");
                }
                return null;
            }
            String value = values.get(field).strip();
            if (value.length() > longest) {
                error(field, "TOO_LONG");
            } else if (value.chars().anyMatch(c -> Character.isISOControl(c) && c != '\n' && c != '\r' && c != '\t')) {
                error(field, "INVALID_CHARACTERS");
            }
            return value;
        }

        private <E extends Enum<E>> E choice(String field, Class<E> type) {
            if (!has(field)) {
                error(field, "REQUIRED");
                return null;
            }
            String value = values.get(field).strip().toUpperCase(java.util.Locale.ROOT);
            return Arrays.stream(type.getEnumConstants()).filter(option -> option.name().equals(value)).findFirst()
                    .orElseGet(() -> {
                        error(field, "NOT_ALLOWED");
                        return null;
                    });
        }

        private Double number(String field, double highest, double lowest) {
            if (!has(field)) {
                return null;
            }
            try {
                double value = Double.parseDouble(values.get(field).strip());
                if (value >= lowest && value <= highest) {
                    return value;
                }
                error(field, "OUT_OF_RANGE");
            } catch (NumberFormatException exception) {
                error(field, "NOT_A_NUMBER");
            }
            return null;
        }

        private List<String> colors() {
            String joined = text("colors", 200, true);
            if (joined == null) {
                return null;
            }
            List<String> colors = Arrays.stream(joined.split("\\|", -1)).map(String::strip).toList();
            if (colors.size() > 5 || colors.stream().anyMatch(color -> color.isEmpty() || color.length() > 32)) {
                error("colors", "NOT_ALLOWED");
            }
            return colors;
        }

        /** Reports are valid until the end of that day. */
        private Instant lastDay(ZoneId zone) {
            if (!has("validUntil")) {
                return null;
            }
            try {
                Instant end = LocalDate.parse(values.get("validUntil").strip()).plusDays(1).atStartOfDay(zone).toInstant();
                if (end.isAfter(Instant.now())) {
                    return end;
                }
                error("validUntil", "IN_THE_PAST");
            } catch (DateTimeParseException exception) {
                error("validUntil", "NOT_A_DATE");
            }
            return null;
        }
    }
}
