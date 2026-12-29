"""Second layer of privacy: hides people. `sanitize` hides their contact data first.

A pattern cannot find every name. It covers how these posts usually introduce a person; the candidate review is the last barrier.
"""
import re
from uuid import NAMESPACE_URL, UUID, uuid5

from .models import Post, SourceType
from .privacy import sanitize

VERSION = "2"
PROFILE = "PROFILE"  # source_id of every original that was published by a profile

_WORD = r"[A-ZÁÉÍÓÚÜÑ][\wáéíóúüñ'’-]+"
_STOP = (r"(?!(?:Urgencia|Urgente|Whats?App|Facebook|Messenger|Interno|Inbox|Privado|Este|Esta|Nosotros|Los|Las|El|La|Mi|Su|"
         r"Quien|Cualquier|Se|Si|Por|Favor|En|Al|Un|Una)\b)")
_NAME = rf"{_STOP}{_WORD}(?:\s+(?:(?:de|del|la|los)\s+){{0,2}}{_STOP}{_WORD}){{0,2}}"
_BEFORE = (
    r"\b(?:sr|sra|srta|dra?|ing|lic|lcda?|don|doña|señora?|señorita|doctora?)\b\.?\s+",
    r"\b(?:soy|me llamo|mi nombre es|att?e?\.?|atentamente|dueñ[oa]s?(?:\s+es)?|propietari[oa]|responsable|titular|preguntar por|"
    r"publicado por|beneficiari[oa])\b\s*[:,.\-]?\s+",
    r"(?<!responde )\ba nombre de\s+",
    r"\b(?:contact\w*|comunic\w*|llam(?:ar|en|e|a)|escrib\w*|avis\w*|inform\w*|habl\w*)\b(?:\s+\w+){0,2}?\s+(?:a|con)\s*:?\s+",
)
NAME_RE = re.compile(rf"((?i:{'|'.join(_BEFORE)}))({_NAME})")
RULES = {
    "LINK": (re.compile(r"(?:https?://|www\.)\S+|\b(?:[\w-]+\.)*(?:facebook|instagram|tiktok|fb|t|x|twitter)\.(?:com|me|watch)/\S+", re.I),
             "[ENLACE_ELIMINADO]"),
    "HANDLE": (re.compile(r"(?<![\w.])@[\w.]{2,}"), "[USUARIO_ELIMINADO]"),
    "PHONE": (re.compile(r"\+\d{1,3}(?:[ .()/\-]*\d){7,12}(?!\d)|(?<!\d)0[ .()\-]*[2-9](?:[ .()\-]*\d){7,}"
                         r"|(?i:(?<=tel )|(?<=telf )|(?<=tel\. )|(?<=telf\. )|(?<=cel )|(?<=cel\. ))\d(?:[ .\-]?\d){5,8}(?!\d)"),
              "[TELEFONO_ELIMINADO]"),
}


def redact_people(text: str) -> tuple[str, set[str]]:
    found = set()
    for kind, (pattern, replacement) in RULES.items():
        text, count = pattern.subn(replacement, text)
        if count:
            found.add(kind)
    text, count = NAME_RE.subn(r"\1[NOMBRE_ELIMINADO]", text)
    if count:
        found.add("PERSON_NAME")
    return text, found


def post_uuid(post: Post) -> UUID:
    """Public identity of an original. The same post always gives the same one."""
    if post.source_id == PROFILE:
        return UUID(post.post_id)
    return uuid5(NAMESPACE_URL, f"huellamap:{post.platform}:{post.source_id}:{post.post_id}")


def protect(post: Post) -> Post:
    """Removes what identifies a person, before anything is stored. Applying it twice changes nothing.

    The link of a profile names its owner, so the link of the group where the post was shared replaces it. The identity of the
    original is kept as a one-way UUID, so a repost from another group is still recognised as the same original.
    """
    if post.source_type is SourceType.PROFILE and post.source_id != PROFILE:
        post.post_id = str(post_uuid(post))
        post.source_id = PROFILE
        post.source_name = None
        if not post.shared_in:
            raise ValueError("a post of a profile needs the group where it was shared")
        post.post_url = post.shared_in[0].post_url
    post.description, found = redact_people(post.description)
    post.sensitive_info_types = sorted({*post.sensitive_info_types, *found})
    if post.source_name:
        post.source_name = redact_people(sanitize(post.source_name)[0])[0]
    for share in post.shared_in:
        share.source_name = redact_people(sanitize(share.source_name)[0])[0]
    return post
