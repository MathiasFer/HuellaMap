"""Which sources may be read. A source without a valid authorization is never opened."""
from dataclasses import dataclass
from datetime import date

REQUIRED = {"url", "visibility", "basis", "approved_on", "expires_on"}


class UnauthorizedSource(ValueError):
    pass


@dataclass(frozen=True)
class AuthorizedSource:
    key: str
    basis: str
    expires_on: date


def authorize(entry: dict, key: str | None, today: date) -> AuthorizedSource:
    """HM-59 only allows public sources, and each one needs a written reason that expires."""
    if not isinstance(entry, dict) or set(entry) != REQUIRED:
        raise UnauthorizedSource(f"needs exactly these fields: {', '.join(sorted(REQUIRED))}")
    if not key:
        raise UnauthorizedSource("the url is not a group")
    if entry["visibility"] != "PUBLIC":
        raise UnauthorizedSource("only public sources are allowed")
    if not isinstance(entry["basis"], str) or len(entry["basis"].strip()) < 10:
        raise UnauthorizedSource("explain why it may be read")
    try:
        approved, expires = (date.fromisoformat(entry[name]) for name in ("approved_on", "expires_on"))
    except (TypeError, ValueError):
        raise UnauthorizedSource("approved_on and expires_on must be dates") from None
    if not approved <= today < expires:
        raise UnauthorizedSource("the authorization is not valid today")
    return AuthorizedSource(key, entry["basis"], expires)
