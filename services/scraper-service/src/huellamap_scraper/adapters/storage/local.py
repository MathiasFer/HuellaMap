"""Persistencia en disco. En producción se reemplaza por PostgreSQL y S3."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from ...domain.coverage import Coverage
from ...domain.models import Image, Post, Share, SourceType, StoredImage


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(content)
    tmp.replace(path)  # atómico: nunca queda un archivo a medias


def _read_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _write_json(path: Path, data) -> None:
    _write(path, json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8"))


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def post_to_dict(post: Post) -> dict:
    """Contrato JSON que consume el resto de HuellaMap."""
    return {
        "platform": post.platform,
        "post_id": post.post_id,
        "source_id": post.source_id,
        "source_name": post.source_name,
        "source_type": post.source_type,
        "is_monitored_source": post.is_monitored_source,
        "post_url": post.post_url,
        "description": post.description,
        "has_sensitive_info": post.has_sensitive_info,
        "sensitive_info_types": post.sensitive_info_types,
        "published_at": _iso(post.published_at),
        "collected_at": _iso(post.collected_at),
        "shared_in": [vars(s) | {"published_at": _iso(s.published_at)} for s in post.shared_in],
        "images": [{"url": i.url, "storage_key": i.storage_key} for i in post.images],
    }


def post_from_dict(data: dict) -> Post:
    fields = {k: v for k, v in data.items() if k != "has_sensitive_info"}
    return Post(**fields | {
        "source_type": SourceType(data["source_type"]),
        "published_at": datetime.fromisoformat(data["published_at"]),
        "collected_at": datetime.fromisoformat(data["collected_at"]),
        "shared_in": [
            Share(**s | {"published_at": datetime.fromisoformat(s["published_at"])})
            for s in data["shared_in"]
        ],
        "images": [Image(**i) for i in data["images"]],
    })


class JsonPostRepository:
    def __init__(self, path: Path):
        self.path = path

    def _load(self) -> dict:
        return {p.identity: p for p in map(post_from_dict, _read_json(self.path, []))}

    def _save(self, posts: dict) -> None:
        ordered = sorted(posts.values(), key=lambda p: p.published_at, reverse=True)
        _write_json(self.path, [post_to_dict(p) for p in ordered])

    def add_new(self, posts: list[Post]) -> int:
        saved = self._load()
        before = len(saved)
        for post in posts:
            if post.identity in saved:
                saved[post.identity].add_shares(post.shared_in)
            else:
                saved[post.identity] = post
        self._save(saved)
        return len(saved) - before

    def with_pending_images(self, since: datetime) -> list[Post]:
        return [
            p for p in self._load().values()
            if p.collected_at >= since and any(not i.storage_key for i in p.images)
        ]

    def update(self, posts: list[Post]) -> None:
        self._save(self._load() | {p.identity: p for p in posts})


class JsonCheckpointRepository:
    def __init__(self, path: Path):
        self.path = path

    def group_ids(self) -> set[str]:
        return set(_read_json(self.path, {}))

    def get(self, group_id: str) -> Coverage | None:
        saved = _read_json(self.path, {}).get(group_id)
        if not saved or "covered_until" not in saved:
            return None
        return Coverage(datetime.fromisoformat(saved["covered_from"]), datetime.fromisoformat(saved["covered_until"]))

    def save(self, group_id: str, source_key: str, coverage: Coverage) -> None:
        state = _read_json(self.path, {})
        state[group_id] = {
            "source_key": source_key,
            "covered_from": coverage.covered_from.isoformat(),
            "covered_until": coverage.covered_until.isoformat(),
        }
        _write_json(self.path, state)


class LocalImageStorage:
    def __init__(self, root: Path):
        self.root = root

    def find(self, key: str) -> StoredImage | None:
        path = self.root / key
        return self._describe(key, path.read_bytes()) if path.exists() else None

    def save(self, key: str, content: bytes) -> StoredImage:
        _write(self.root / key, content)
        return self._describe(key, content)

    @staticmethod
    def _describe(key: str, content: bytes) -> StoredImage:
        return StoredImage(key, hashlib.sha256(content).hexdigest(), len(content))
