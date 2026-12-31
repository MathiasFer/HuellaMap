"""Which interval of a source still has to be read. Each reading goes from the present back to a date, so the coverage is one interval."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

EARLIEST = datetime(2026, 12, 28, tzinfo=timezone(timedelta(hours=-5)))  # nothing older may be collected
WINDOW = timedelta(hours=36)


@dataclass(frozen=True)
class Coverage:
    """A complete reading saw everything that was visible between these dates."""

    covered_from: datetime
    covered_until: datetime


def oldest_allowed(now: datetime, earliest: datetime = EARLIEST) -> datetime:
    return max(earliest, now - WINDOW)


def pending_from(coverage: Coverage | None, now: datetime, overlap: timedelta, earliest: datetime = EARLIEST) -> datetime:
    """The overlap finds the posts that a moderator approved late. It never goes beyond the window."""
    oldest = oldest_allowed(now, earliest)
    return max(oldest, coverage.covered_until - overlap) if coverage else oldest


def missed(coverage: Coverage | None, now: datetime, earliest: datetime = EARLIEST) -> tuple[datetime, datetime] | None:
    """What was never read and is already outside the window. It cannot be recovered, so it is shown and not hidden."""
    oldest = oldest_allowed(now, earliest)
    return (coverage.covered_until, oldest) if coverage and coverage.covered_until < oldest else None


def extend(coverage: Coverage | None, since: datetime, until: datetime) -> Coverage:
    """After a complete reading. With a gap in between, the old interval is not joined to the new one."""
    if coverage and since <= coverage.covered_until:
        return Coverage(min(coverage.covered_from, since), max(coverage.covered_until, until))
    return Coverage(since, until)
