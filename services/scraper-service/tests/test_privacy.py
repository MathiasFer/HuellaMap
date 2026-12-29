import unittest

from huellamap_scraper.domain.privacy import sanitize


class SanitizeTest(unittest.TestCase):
    def test_hides_private_data(self):
        cases = {
            "llama 0987654321 ya": "PHONE",
            "+593 98 765 4321": "PHONE",
            "(02) 2345678": "PHONE",
            "0️⃣9️⃣8️⃣7️⃣6️⃣5️⃣4️⃣3️⃣2️⃣1️⃣": "PHONE",
            "𝟎𝟗𝟖𝟕𝟔𝟓𝟒𝟑𝟐𝟏": "PHONE",
            "0/9/8/7/65/4/3/2/1": "PHONE",
            "wa.me/593987654321": "PHONE",
            "a@b.com": "EMAIL",
            "CI: 1700000001": "ID_NUMBER",
            "Cuenta de Ahorros #2200000001": "BANK_ACCOUNT",
            "aporta al #2200000001": "OTHER_NUMBER",
        }
        for text, kind in cases.items():
            with self.subTest(text):
                clean, found = sanitize(text)
                self.assertEqual(found, {kind})
                self.assertIn("ELIMINAD", clean)

    def test_keeps_addresses_and_dates(self):
        for text in (
            "Av. 10 de Agosto N24-15 y Colón, 18:00",
            "Se perdió el 09/12/2026 18:00",
            "02-12-2026 a las 18",
            "cuenta con 3 vacunas",
            "facebook.com/photo?fbid=1220000000001",
        ):
            with self.subTest(text):
                self.assertEqual(sanitize(text), (text, set()))
