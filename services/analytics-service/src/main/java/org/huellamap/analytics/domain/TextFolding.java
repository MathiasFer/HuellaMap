package org.huellamap.analytics.domain;

import java.text.Normalizer;
import java.util.Locale;

/** Case and accent insensitive keys and clean display forms for user-entered text. */
public final class TextFolding {
    private TextFolding() {
    }

    /** Lower case, without accents, single-spaced; null when blank. */
    public static String fold(String text) {
        String clean = clean(text);
        if (clean == null) {
            return null;
        }
        return Normalizer.normalize(clean, Normalizer.Form.NFD).replaceAll("\\p{M}", "").toLowerCase(Locale.ROOT);
    }

    /** Trimmed and single-spaced; null when blank. */
    public static String clean(String text) {
        if (text == null) {
            return null;
        }
        String collapsed = text.trim().replaceAll("\\s+", " ");
        return collapsed.isEmpty() ? null : collapsed;
    }
}
