"""The real browser against an invented page. Nothing leaves this computer."""
import asyncio
import json

import pytest

from huellamap_scraper.adapters.facebook.browser import FacebookFeedSource
from huellamap_scraper.application.ports import SessionExpired
from tests.feed import GROUP, NOW, START, story


def page(stories):
    group = {"__typename": "Group", "id": GROUP, "name": "Mascotas de prueba", "url": f"https://www.facebook.com/groups/{GROUP}/"}
    data = "".join(f'<script type="application/json">{json.dumps(item)}</script>' for item in (group, *stories))
    return f"""<html><body style="height:5000px">{data}<script>
      let asked = 0;
      addEventListener("scroll", () => asked++ || fetch("/api/graphql/", {{method: "POST", headers: {{"x-fb-friendly-name": "GroupsCometFeedTest"}}}}));
    </script></body></html>"""


def read(tmp_path, cookie):
    cookies = tmp_path / "cookies.json"
    cookies.write_text(json.dumps([{"name": cookie, "value": "invented", "domain": ".facebook.com"}]), encoding="utf-8")
    old = [story(n) for n in range(2000, 2003)]  # before the cutoff
    requests = []

    async def answer(route):
        requests.append(route.request.url)
        if "graphql" in route.request.url:
            await route.fulfill(content_type="text/html", body="\n".join(json.dumps({"data": s}) for s in old))
        else:
            await route.fulfill(content_type="text/html", body=page([story(1), story(2)]))

    async def run():
        async with FacebookFeedSource(cookies, headless=True, max_scrolls=5) as source:
            await source._context.route("**/*", answer)
            return await source.read_group(GROUP, {GROUP}, lambda _: START)
    return asyncio.run(run()), requests


def test_reads_the_page_and_the_next_posts(tmp_path):
    feed, requests = read(tmp_path, "c_user")
    assert {post.post_id for post in feed.posts} == {"1001", "1002"} and feed.group_name == "Mascotas de prueba"
    assert feed.complete and feed.newest_at < NOW and any("graphql" in url for url in requests)


def test_without_a_session_it_stops(tmp_path):
    with pytest.raises(SessionExpired):
        read(tmp_path, "other")
