"""Detecta y oculta datos privados. Las direcciones se conservan a propósito."""
import re
import unicodedata

INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
_SEP = r"[\s.\-()\ufe0f\u20e3/]*"  # separadores entre dígitos, incluidos los emojis 0️⃣9️⃣
_NOT_DATE = r"(?!\d{1,2}[/.\-](?:0?[1-9]|1[0-2])[/.\-]20\d\d)"
# El orden importa: lo que tiene etiqueta (cédula, cuenta) va antes que los teléfonos.
SENSITIVE = {
    "ID_NUMBER": (
        re.compile(r"(\b(?:C\.?\s?[IC]|c[eé]dula|RUC)\b\W{0,6})\d{9}-?\d(?:\d{3})?(?!\d)", re.I),
        r"\1[IDENTIFICACION_ELIMINADA]",
    ),
    "BANK_ACCOUNT": (
        re.compile(r"(\b(?:ahorros?|corriente|cuenta|cta)\b[^\d]{0,25})\d(?:[ \-]?\d){7,}", re.I),
        r"\1[CUENTA_ELIMINADA]",
    ),
    "PHONE": (
        re.compile(
            r"(?:https?://)?(?:wa\.me|api\.whatsapp\.com)/\S+"
            rf"|(?<!\d){_NOT_DATE}(?:\+?593(?:{_SEP}\d){{8,10}}|0{_SEP}9(?:{_SEP}\d){{8}}"
            rf"|\(?0{_SEP}2(?:{_SEP}\d){{7}}|9\d{{8}})(?!\d)"
        ),
        "[TELEFONO_ELIMINADO]",
    ),
    "EMAIL": (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[CORREO_ELIMINADO]"),
    # Número largo sin etiqueta (suele ser cuenta o cédula); no toca los IDs dentro de enlaces.
    "OTHER_NUMBER": (re.compile(r"(?<![\w/=.\-])\d{10,13}(?!\d)"), "[NUMERO_ELIMINADO]"),
}


def sanitize(text: str):
    """Devuelve (texto sin datos de contacto, tipos de dato encontrados)."""
    text = INVISIBLE_RE.sub("", unicodedata.normalize("NFKC", text))
    found = set()
    for kind, (pattern, replacement) in SENSITIVE.items():
        text, count = pattern.subn(replacement, text)
        if count:
            found.add(kind)
    return re.sub(r"\s+", " ", text).strip(), found
