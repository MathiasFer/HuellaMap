"""Provider without network or cost, for local development. It only knows a few words, and its low confidence sends every post to
review. It never replaces a model."""
import json
import re

CONFIDENCE = 0.5
RULES = {
    "type": (("LOST", r"se perdi[óo]|perdid[oa]s?|se busca|desaparecid[oa]|se escap[óo]|extraviad[oa]"),
             ("ADOPTION", r"(?:en|dar en|busca) adopci[óo]n|adopt[ae]\w*|busca(?:n)? hogar"),
             ("FOUND", r"encontr(?:é|ado|ada|amos)|encontrad[oa]|rescatad[oa]|apareci[óo]"),
             ("SIGHTED", r"visto|vista|vi un[oa]?|acabo de ver|deambulando")),
    "species": (("DOG", r"perr[oa]s?|perrit[oa]s?|cachorr[oa]s?|canin[oa]"), ("CAT", r"gat[oa]s?|gatit[oa]s?|minin[oa]")),
    "sex": (("FEMALE", r"hembras?|perrit?as?|gatit?as?"), ("MALE", r"machos?")),
    "size": (("Pequeño", r"pequeñ[oa]"), ("Mediano", r"median[oa]"), ("Grande", r"grandes?")),
}


class LocalRules:
    name = "local-rules:1"

    def read_text(self, text, timeout):
        fields = dict.fromkeys(("type", "species", "sex", "size", "colors", "ageRange", "location", "description"))
        for field, options in RULES.items():
            for value, words in options:
                if match := re.search(rf"\b(?:{words})\b", text, re.I):
                    fields[field] = {"value": value, "confidence": CONFIDENCE, "evidence": match[0]}
                    break
        if match := re.search(r"\b\d{1,2} (?:años?|meses)\b", text, re.I):
            fields["ageRange"] = {"value": match[0], "confidence": CONFIDENCE, "evidence": match[0]}
        relevant = bool(fields["type"] and fields["species"])
        return json.dumps({"relevant": relevant, "relevanceConfidence": CONFIDENCE, **fields})

    def look_at(self, images, timeout):
        return json.dumps({"animalPresent": False, "species": None, "size": None, "colors": None})
