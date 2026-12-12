package org.huellamap.analytics.domain;

import java.util.Map;

/** Same treatment as {@link SizeCategory} for the free-text approximate age. */
public enum AgeCategory {
    YOUNG, JUVENILE, ADULT, SENIOR, OTHER;

    private static final Map<String, AgeCategory> WORDS = Map.ofEntries(
            Map.entry("cachorro", YOUNG), Map.entry("cachorra", YOUNG), Map.entry("cria", YOUNG),
            Map.entry("bebe", YOUNG), Map.entry("puppy", YOUNG), Map.entry("kitten", YOUNG),
            Map.entry("joven", JUVENILE), Map.entry("juvenil", JUVENILE),
            Map.entry("adulto", ADULT), Map.entry("adulta", ADULT), Map.entry("adult", ADULT),
            Map.entry("senior", SENIOR), Map.entry("mayor", SENIOR), Map.entry("anciano", SENIOR),
            Map.entry("anciana", SENIOR), Map.entry("viejo", SENIOR), Map.entry("vieja", SENIOR));

    /** Null for blank input (unknown), otherwise a category. */
    public static AgeCategory fromText(String text) {
        return Categories.match(text, WORDS, OTHER);
    }
}
