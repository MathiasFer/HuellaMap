import base64
import json
import unittest

from huellamap_scraper.adapters.facebook.parser import find_stories, to_post
from huellamap_scraper.domain.models import SourceType

GROUP, OTHER = "100", "200"


def media(kind, id_):
    node = {"__typename": kind, "id": id_}
    if kind == "Photo":
        node["image"] = {"uri": f"https://cdn/{id_}_small.jpg"}
        node["viewer_image"] = {"uri": f"https://cdn/{id_}.jpg"}
    return {"media": node}


def content(text=None, attachments=(), **extra):
    return {"message": {"text": text}, "attachments": list(attachments), **extra}


def story(content_story):
    return {
        "__typename": "Story",
        "post_id": "1",
        "creation_time": 1798510503,
        "permalink_url": f"https://www.facebook.com/groups/{GROUP}/posts/1/",
        "comet_sections": {"content": {"story": content_story}},
    }


def parse(content_story, monitored=frozenset()):
    return to_post(story(content_story), GROUP, "Grupo", set(monitored))


class ParserTest(unittest.TestCase):
    def test_own_post(self):
        post = parse(content("Se busca a Toby 0987654321", [media("Photo", "7")]))
        self.assertEqual(post.description, "Se busca a Toby [TELEFONO_ELIMINADO]")
        self.assertTrue(post.has_sensitive_info)
        self.assertEqual(post.shared_in, [])
        self.assertEqual((post.source_id, post.source_type), (GROUP, SourceType.GROUP))
        self.assertEqual([i.url for i in post.images], ["https://cdn/7.jpg"])
        self.assertEqual(post.published_at.isoformat(), "2026-12-29T02:15:03+00:00")

    def test_discards_videos_and_empty_posts(self):
        self.assertIsNone(parse(content("mira", [media("Video", "1")])))
        self.assertIsNone(parse(content()))

    def test_keeps_only_photos_when_mixed_with_video(self):
        post = parse(content("mira", [media("Video", "1"), media("Photo", "2")]))
        self.assertEqual([i.url for i in post.images], ["https://cdn/2.jpg"])

    def share(self, text="perdido", group_id=None, attachments=()):
        url = f"https://www.facebook.com/groups/{group_id}/posts/9/" if group_id else "https://fb/u/9"
        original = content(
            text, attachments, id="x", post_id="9", permalink_url=url, actors=[{"id": "55"}],
            creation_time=1798500000, target_group={"id": group_id} if group_id else None,
        )
        return parse(content("ayuden", attached_story=original), {GROUP, OTHER})

    def test_share_returns_the_original(self):
        post = self.share(group_id="300")
        self.assertEqual((post.source_id, post.post_id), ("300", "9"))
        self.assertEqual(post.description, "perdido")
        self.assertEqual(post.published_at.timestamp(), 1798500000)
        self.assertEqual([(s.source_id, s.post_id) for s in post.shared_in], [(GROUP, "1")])

    def test_origin_of_shares(self):
        self.assertTrue(self.share(group_id=OTHER).is_monitored_source)
        self.assertFalse(self.share(group_id="300").is_monitored_source)
        profile = self.share()
        self.assertEqual((profile.source_type, profile.source_id), (SourceType.PROFILE, "55"))
        self.assertIsNone(profile.source_name)

    def test_uses_sharer_text_when_original_has_none(self):
        post = self.share(text=None, attachments=[media("Photo", "1")])
        self.assertEqual(post.description, "ayuden")

    def test_discards_unavailable_original(self):
        gone = {"styles": {"__typename": "StoryAttachmentUnavailableStyleRenderer"}}
        self.assertIsNone(parse(content("ayuda", [gone])))

    def test_share_of_a_share_reaches_the_original(self):
        id_ = base64.b64encode(b"S:_I55:99:99").decode()
        layout = content(
            "texto original", [media("Photo", "3")], id=id_,
            comet_sections={"metadata": {"id": id_, "url": "https://fb/u/99"}},
        )
        middle = content("comparto", id="m", attached_story={"id": id_, "actors": [{"id": "55"}]})
        middle["comet_sections"] = {"attached_story": {"story": {"attached_story": {
            "comet_sections": {"attached_story_layout": {"story": layout}}}}}}
        post = parse(content("ayuden", attached_story=middle))
        self.assertEqual(post.description, "texto original")
        self.assertEqual(len(post.images), 1)
        self.assertEqual(post.post_id, "99")
        self.assertEqual(post.post_url, "https://fb/u/99")

    def test_reads_streamed_graphql(self):
        text = "\n".join(json.dumps({"data": d}) for d in (story(content("a")), {"otro": 1}))
        self.assertEqual(len(find_stories(text)), 1)
