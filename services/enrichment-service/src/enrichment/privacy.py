"""Second line of defence against contact data. The Scraper sanitizer is the first one."""
import re

CONTACT = re.compile(
    r"[\w.%+-]+@[\w-]+\.[\w.-]+"  # email
    r"|(?<!\d)(?:\+\d{1,3}|0)[ .()-]*[2-9](?:[ .()-]*\d){7,}"  # phone; a date such as 05-12-2026 has fewer digits
    r"|(?:https?://|www\.|wa\.me/)\S+",
    re.IGNORECASE)


def has_contact_data(text: str) -> bool:
    return CONTACT.search(text) is not None
