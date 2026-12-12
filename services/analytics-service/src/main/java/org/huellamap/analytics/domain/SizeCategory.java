package org.huellamap.analytics.domain;

import java.util.Map;

/**
 * Reports stores the animal size as free text (the form suggests "Ej. mediano"). Analytics keeps
 * only a category: recognised words map to a size, anything else is {@link #OTHER}. The original
 * text is never stored, so a size field misused for personal details cannot leak.
 */
public enum SizeCategory {
    SMALL, MEDIUM, LARGE, OTHER;

    private static final Map<String, SizeCategory> WORDS = Map.ofEntries(
            Map.entry("pequeno", SMALL), Map.entry("pequena", SMALL), Map.entry("chico", SMALL),
            Map.entry("chica", SMALL), Map.entry("small", SMALL),
            Map.entry("mediano", MEDIUM), Map.entry("mediana", MEDIUM), Map.entry("medium", MEDIUM),
            Map.entry("grande", LARGE), Map.entry("large", LARGE));

    /** Null for blank input (unknown), otherwise a category. */
    public static SizeCategory fromText(String text) {
        return Categories.match(text, WORDS, OTHER);
    }
}
