package org.huellamap.analytics.domain;

import java.util.Map;

final class Categories {
    private Categories() {
    }

    /**
     * Maps free text to a category when its words name exactly one category. Text naming none or
     * several categories maps to {@code other}, and blank text is unknown (null).
     */
    static <T> T match(String text, Map<String, T> words, T other) {
        String folded = TextFolding.fold(text);
        if (folded == null) {
            return null;
        }
        T found = null;
        for (String word : folded.split("[^a-z]+")) {
            T category = words.get(word);
            if (category == null) {
                continue;
            }
            if (found != null && found != category) {
                return other;
            }
            found = category;
        }
        return found == null ? other : found;
    }
}
