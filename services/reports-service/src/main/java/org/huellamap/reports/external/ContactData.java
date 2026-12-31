package org.huellamap.reports.external;

import java.util.regex.Pattern;

/** Finds phones, emails, links and account names. Contact happens in the original publication, never here. */
final class ContactData {
    private static final Pattern DATE = Pattern.compile("\\b(\\d{4}-\\d{1,2}-\\d{1,2}|\\d{1,2}[-/.]\\d{1,2}[-/.]\\d{2,4})\\b");
    private static final Pattern CONTACT = Pattern.compile(
            "@\\w|https?://|www\\.|\\bwa\\.me|\\b[\\w-]+\\.(com|net|org|ec|me)\\b|(?<!\\d)\\+?\\d(?:[\\s().-]*\\d){6,14}(?!\\d)",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CHARACTER_CLASS);

    private ContactData() {
    }

    static boolean in(String text) {
        return text != null && CONTACT.matcher(DATE.matcher(text).replaceAll(" ")).find();
    }
}
