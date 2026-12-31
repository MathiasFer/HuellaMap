"""Runs the worker of the candidate's Scraper once, for the request of an administrator. Only the page of the platform is replaced.

Reads the posts from standard input, [{"number": 1, "text": "..."}, ...], or the word "fifty" for the set of the service's tests.
Parsing, privacy, PostgreSQL, storage, outbox and RabbitMQ are the real ones of the image. It prints one JSON line.
"""
import json
import sys
import time
import types
from contextlib import asynccontextmanager

# The feed validates events with jsonschema, a test dependency that the image does not carry. This run does not validate them.
sys.modules.setdefault("jsonschema", types.SimpleNamespace(Draft202012Validator=lambda *_, **__: None, FormatChecker=lambda: None))
sys.path.insert(0, "/repo/services/scraper-service")

from huellamap_scraper.adapters.postgres import connect  # noqa: E402
from huellamap_scraper.adapters.postgres.repositories import PostgresRuns, single_run  # noqa: E402
from huellamap_scraper.config import Settings  # noqa: E402
from huellamap_scraper.worker import run_once  # noqa: E402
from tests.feed import Downloader, Source, fifty, story  # noqa: E402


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
    settings, source = Settings.from_env(), Source(stories(json.load(sys.stdin)))

    @asynccontextmanager
    async def opened(_settings):
        yield source

    with connect(settings.database_url) as database, single_run(database):
        state = run_once(database, settings, open_source=opened, downloader=Downloader())
        pending = database.execute("SELECT count(*) FROM outbox WHERE published_at IS NULL").fetchone()[0]
        run = PostgresRuns(database).recent(1)
    print(json.dumps({"state": state, "stored": run[0]["postsStored"] if run else 0, "not_sent": pending}))


if __name__ == "__main__":
    main()
