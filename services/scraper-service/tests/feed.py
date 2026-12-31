"""Fifty synthetic posts in the format of the platform. Nothing comes from real people."""
import hashlib
import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from PIL import Image as Picture

from huellamap_scraper.adapters.facebook.parser import find_stories, to_post
from huellamap_scraper.application.ports import GroupFeed

GROUP = "100"
NOW = datetime.now(UTC).replace(microsecond=0)
START = NOW - timedelta(days=1)
PEOPLE = ("Juana Quishpe", "Carlos Andrade", "Rosa Elena Vaca")
# As long as a real one. A short number also appears by chance inside a random UUID, whose groups have at most 12 digits.
AUTHOR = "100055005500550"
CONTACTS = ("0987654321", "+593 98 765 4321", "ana.prueba@example.org", "https://www.facebook.com/juana.quishpe.9")
SCHEMA = Draft202012Validator(json.loads((Path(__file__).resolve().parents[3] / "contracts/events/scraper/v1/schema.json")
                                         .read_text(encoding="utf-8")), format_checker=FormatChecker())


def photo(id_):
    return {"media": {"__typename": "Photo", "id": id_, "viewer_image": {"uri": f"https://scontent.fbcdn.net/{id_}.jpg?sig=secret"}}}


def story(number, attached=None, photos=1):
    text = (f"Se perdió una perrita café número {number} cerca del parque La Carolina. Contactar a {PEOPLE[number % 3]} "
            f"al {CONTACTS[number % 4]}")
    node = {"__typename": "Story", "post_id": str(1000 + number), "creation_time": int((NOW - timedelta(minutes=number)).timestamp()),
            "permalink_url": f"https://www.facebook.com/groups/{GROUP}/posts/{1000 + number}/",
            "comet_sections": {"content": {"story": {"message": {"text": text}, "attachments": [photo(f"{number}{i}") for i in range(photos)]}}}}
    if attached:
        node["comet_sections"]["content"]["story"]["attached_story"] = attached
    return node


def from_profile(number, post_id="77"):
    return {"id": "x", "post_id": post_id, "permalink_url": "https://www.facebook.com/juana.quishpe.9/posts/77",
            "actors": [{"id": AUTHOR, "name": "Juana Quishpe"}], "creation_time": int(NOW.timestamp()) - 60 * number,
            "message": {"text": f"Encontré un gatito {number}. Soy Juana Quishpe"}, "attachments": []}


def fifty():
    """30 own posts, 10 shared from other profiles and 10 without images."""
    return [story(n) if n < 30 else story(n, from_profile(n, f"77{n}")) if n < 40 else story(n, photos=0) for n in range(50)]


def feed(stories, complete=True):
    posts = [to_post(s, GROUP, "Mascotas de prueba", {GROUP}) for s in find_stories("\n".join(json.dumps(s) for s in stories))]
    return GroupFeed(GROUP, "Mascotas de prueba", NOW, complete, posts=[p for p in posts if p])


class Source:
    def __init__(self, stories, complete=True):
        self.stories, self.complete = stories, complete

    async def read_group(self, key, monitored, cutoff_for):
        self.cutoff = cutoff_for(key)
        return feed(self.stories, self.complete)


def picture(color="brown", kind="JPEG", size=(64, 48), **options):
    output = BytesIO()
    Picture.new("RGB", size, color).save(output, kind, **options)
    return output.getvalue()


class Downloader:
    """A different picture for each link."""
    def __init__(self, failure=None):
        self.failure, self.calls = failure, 0

    def download(self, url):
        self.calls += 1
        if self.failure:
            raise self.failure
        return picture("#" + hashlib.sha256(url.encode()).hexdigest()[:6])


def private_data(text):
    return [secret for secret in (*CONTACTS, *PEOPLE, "juana.quishpe", AUTHOR, "98 765", "Quishpe") if secret in text]
