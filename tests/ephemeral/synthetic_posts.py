"""Runs the collection of the candidate's Scraper with synthetic posts: only the page of the platform is replaced.

Reads the posts from standard input, [{"number": 1, "text": "..."}, ...], or the word "fifty" for the set of the service's tests.
Parsing, privacy, PostgreSQL, storage, outbox and RabbitMQ are the real ones of the image. It prints one JSON line.
"""
import asyncio
import json
import os
import sys
import time
import types

# The feed validates events with jsonschema, a test dependency that the image does not carry. This run does not validate them.
sys.modules.setdefault("jsonschema", types.SimpleNamespace(Draft202012Validator=lambda *_, **__: None, FormatChecker=lambda: None))
sys.path.insert(0, "/repo/services/scraper-service")

import boto3  # noqa: E402
from huellamap_scraper.adapters.http_images import CleanImageDownloader  # noqa: E402
from huellamap_scraper.adapters.postgres import connect, migrate  # noqa: E402
from huellamap_scraper.adapters.postgres.repositories import PostgresCheckpoints, PostgresOutbox, PostgresPosts  # noqa: E402
from huellamap_scraper.adapters.rabbitmq import RabbitPublisher  # noqa: E402
from huellamap_scraper.adapters.storage.s3 import S3ImageStorage  # noqa: E402
from huellamap_scraper.application.collect_posts import CollectPosts  # noqa: E402
from huellamap_scraper.application.relay import relay  # noqa: E402
from tests.feed import GROUP, START, Downloader, Source, fifty, story  # noqa: E402


def stories(spec):
    if spec == "fifty":
        return fifty()
    result = []
    for post in spec:
        item = story(post["number"], photos=0)
        # story() takes one minute from the date for each number, and here the numbers are large.
        item["creation_time"] = int(time.time()) - 3600
        item["comet_sections"]["content"]["story"]["message"]["text"] = post["text"]
        result.append(item)
    return result


def main():
    storage = boto3.client("s3", endpoint_url=os.environ["S3_ENDPOINT_URL"])
    with connect(os.environ["DATABASE_URL"]) as database:
        migrate(database)
        posts = PostgresPosts(database)
        failed = asyncio.run(CollectPosts(
            Source(stories(json.load(sys.stdin))), posts, PostgresCheckpoints(database), CleanImageDownloader(Downloader()),
            S3ImageStorage(storage, os.environ["S3_BUCKET"], posts.find_photo), START, posts).run([GROUP], {GROUP}))
        publisher = RabbitPublisher(os.environ["RABBITMQ_URL"], "candidate.work", "post.collected")
        sent = relay(PostgresOutbox(database), publisher)
        publisher.close()
    print(json.dumps({"failed": failed, "sent": sent[0], "not_sent": sent[1]}))


if __name__ == "__main__":
    main()
