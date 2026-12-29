"""Traduce el JSON interno de Facebook a entidades del dominio.

Si Facebook cambia su formato, este es el archivo que hay que ajustar.
"""
import base64
import json
import re
from datetime import datetime, timezone

from ...domain.models import Image, Post, Share, SourceType
from ...domain.privacy import sanitize


def parse_documents(text: str) -> list:
    """Un JSON único (HTML inicial) o uno por línea (GraphQL en streaming)."""
    try:
        return [json.loads(text)]
    except json.JSONDecodeError:
        docs = []
        for line in text.splitlines():
            try:
                docs.append(json.loads(line.strip().removeprefix("for (;;);")))
            except json.JSONDecodeError:
                continue
        return docs


def walk(node):
    """Recorre todos los dicts del árbol."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)


def group_key(url: str):
    """ID o nombre del grupo que aparece en una URL."""
    match = re.search(r"/groups/([^/?#]+)", url or "")
    return match.group(1) if match else None


def find_stories(text: str) -> list:
    """Publicaciones completas de grupos (ignora los Story parciales)."""
    return [
        node
        for doc in parse_documents(text)
        for node in walk(doc)
        if node.get("__typename") == "Story"
        and node.get("post_id")
        and node.get("creation_time")
        and node.get("comet_sections")
        and group_key(node.get("permalink_url"))
    ]


def find_group_name(node, group_id: str):
    for item in walk(node):
        if item.get("__typename") == "Group" and item.get("id") == group_id and item.get("name"):
            return item["name"].strip("\ufffd ")
    return None


def extract_photos(attachments) -> dict:
    """{photo_id: url} en la mayor resolución disponible."""
    photos = {}
    for node in walk(attachments):
        if node.get("__typename") != "Photo" or not node.get("id"):
            continue
        for key in ("viewer_image", "photo_image", "image"):
            url = (node.get(key) or {}).get("uri")
            if url:
                photos.setdefault(node["id"], url)
                break
    return photos


def to_datetime(timestamp: int) -> datetime:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc)


def published_at(story: dict) -> datetime:
    return to_datetime(story["creation_time"])


def content_of(story: dict) -> dict:
    return (story["comet_sections"].get("content") or {}).get("story") or {}


def share_chain(story: dict) -> list:
    """[publicación, lo compartido, lo que eso compartía, ...]; el último es el original."""
    chain = [content_of(story)]
    while attached := chain[-1].get("attached_story"):
        # En un compartido de otro compartido, el contenido solo viene en este otro nodo.
        layout = chain[-1]
        for key in ("comet_sections", "attached_story", "story", "attached_story",
                    "comet_sections", "attached_story_layout", "story"):
            layout = layout.get(key) or {}
        chain.append({**layout, **{k: v for k, v in attached.items() if v}})
    return chain


def group_url(group_id: str, post_id: str) -> str:
    return f"https://www.facebook.com/groups/{group_id}/posts/{post_id}/"


def describe_original(story: dict, original: dict, monitored: set[str]) -> dict | None:
    """Datos de la publicación original que alguien compartió con `story`."""
    # Según el nivel, enlace, ID y fecha vienen en distintos nodos con el mismo `id`.
    same = [n for n in walk(story) if n.get("id") and n["id"] == original.get("id")]

    def first(*keys):
        return next((n[k] for k in keys for n in same if n.get(k)), None)

    url = first("permalink_url", "wwwURL", "url")
    post_id = first("post_id")
    if not post_id and original.get("id"):  # base64 de "S:_I<autor>:<post>:<post>"
        decoded = base64.b64decode(original["id"] + "==").decode("utf-8", "ignore")
        post_id = decoded.rsplit(":", 1)[-1]
    if not post_id or not url:
        return None

    common = {
        "post_id": post_id,
        "published_at": to_datetime(first("creation_time") or story["creation_time"]),
    }
    slug = group_key(url)
    group_id = (original.get("target_group") or {}).get("id") or slug
    if group_id:
        if not group_id.isdigit():  # el enlace trae el nombre del grupo en vez de su ID
            group_id = next(
                (n["id"] for n in walk(story) if n.get("__typename") == "Group"
                 and n.get("id") and group_key(n.get("url")) == slug),
                group_id,
            )
        return common | {
            "source_type": SourceType.GROUP,
            "source_id": group_id,
            "source_name": find_group_name([original, story], group_id),
            "is_monitored_source": group_id in monitored or slug in monitored,
            "post_url": group_url(group_id, post_id),
        }
    actor_id = (original.get("actors") or [{}])[0].get("id")
    if not actor_id:
        return None
    return common | {
        "source_type": SourceType.PROFILE,
        "source_id": actor_id,
        "source_name": None,
        "is_monitored_source": False,
        "post_url": url,
    }


def to_post(story: dict, group_id: str, group_name: str, monitored: set[str]) -> Post | None:
    """Traduce un Story al dominio; si es un compartido, devuelve la publicación original.

    None si es un reel/video, si está vacío o si el original ya no está disponible.
    """
    chain = share_chain(story)
    original = chain[-1]
    here = Share(
        source_id=group_id,
        source_name=group_name,
        post_id=story["post_id"],
        post_url=group_url(group_id, story["post_id"]),
        published_at=published_at(story),
    )
    if len(chain) > 1:
        origin, shared_in = describe_original(story, original, monitored), [here]
    else:
        origin, shared_in = vars(here) | {
            "source_type": SourceType.GROUP, "is_monitored_source": True,
        }, []

    kinds = {n.get("__typename") for n in walk(original.get("attachments"))}
    if origin is None or "StoryAttachmentUnavailableStyleRenderer" in kinds:
        return None

    # Si el original no tiene texto, sirve el de quien lo compartió.
    texts = (sanitize((part.get("message") or {}).get("text") or "") for part in reversed(chain))
    description, sensitive = next((t for t in texts if t[0]), ("", set()))
    photos = extract_photos(original.get("attachments"))
    if not photos and ("Video" in kinds or not description):
        return None
    return Post(
        **origin,
        description=description,
        collected_at=datetime.now(timezone.utc),
        sensitive_info_types=sorted(sensitive),
        shared_in=shared_in,
        images=[Image(url) for url in photos.values()],
    )
