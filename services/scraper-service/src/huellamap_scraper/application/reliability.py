"""Polite reading: a pause between groups and few retries, each one later than the previous."""
import asyncio
import logging

from .ports import FeedSource, GroupFeed, SessionExpired

log = logging.getLogger(__name__)


class PatientFeedSource:
    def __init__(self, source: FeedSource, attempts: int = 3, first_delay: float = 30, pause: float = 20, sleep=asyncio.sleep):
        self._source, self._attempts, self._first_delay = source, attempts, first_delay
        self._pause, self._sleep, self._used = pause, sleep, False

    async def read_group(self, group_key, monitored, cutoff_for) -> GroupFeed:
        if self._used:
            await self._sleep(self._pause)
        self._used = True
        for attempt in range(1, self._attempts + 1):
            try:
                return await self._source.read_group(group_key, monitored, cutoff_for)
            except SessionExpired:
                raise  # insisting could block the account
            except Exception as error:
                if attempt == self._attempts:
                    raise
                log.warning("  attempt %d failed: %s", attempt, type(error).__name__)
                await self._sleep(self._first_delay * 2 ** (attempt - 1))
