"""Time rules of an AWS Academy session, used by scripts/clean_account.py.

AWS does not tell when an Academy session ends. Only the lab page shows it, so the operator records it, and everything here
works without AWS. The credentials are a different matter: they can expire or be replaced while the session continues.
"""
import datetime
import re

LONGEST = 240
# Minutes. Estimates, not measurements: HM-57 replaces them with real runs, which the progress file records.
DEFAULTS = {"stop": 5, "backup": 20, "destroy": 15, "rebuild": 40, "update": 20, "events": 10, "split": 15, "e2e-role": 5}
RESERVE = 10
# The first one means that this copy of the credentials is useless. The second one, that AWS refuses valid credentials: Academy
# denies everything to them when the lab ends.
EXPIRED = re.compile(r"ExpiredToken|RequestExpired|InvalidClientTokenId|InvalidAccessKeyId|UnrecognizedClientException|"
                     r"AuthFailure|Unable to locate credentials|security token included in the request is (expired|invalid)", re.I)
DENIED = re.compile(r"voc-cancel-cred|explicit deny in an? (identity-based|service control) policy", re.I)


def problem(text):
    """"expired" or "denied" credentials, or None for any other error."""
    return "expired" if EXPIRED.search(text) else "denied" if DENIED.search(text) else None


def end_of_session(now, remaining=None, ends=None):
    if remaining:
        found = re.fullmatch(r"(\d{1,2}):([0-5]\d)(?::[0-5]\d)?", remaining)
        if not found:
            raise SystemExit("--remaining must be HH:MM, as the lab page shows it")
        end = now + datetime.timedelta(hours=int(found[1]), minutes=int(found[2]))
    else:
        try:
            end = datetime.datetime.fromisoformat(ends)
        except ValueError:
            end = None
        if end is None or end.tzinfo is None:
            raise SystemExit("--ends must have a date and a time zone, for example 2026-12-26T18:30:00-05:00")
    if not 0 < minutes_between(now, end) <= LONGEST:
        raise SystemExit("An Academy session lasts at most 4 hours and must end in the future. Copy the value of the lab page again")
    return end


def minutes_between(now, end):
    return int((end - now).total_seconds() // 60)


def estimate(timings, *steps):
    """Minutes for some steps: a quarter more than the slowest of the last three runs, and never below half of the default."""
    total = 0
    for step in steps:
        measured = [row["steps"][step] for row in timings if step in row.get("steps", {})][-3:]
        total += max(max(measured) * 1.25, DEFAULTS[step] / 2) if measured else DEFAULTS[step]
    return round(total)


def warnings(left, needed):
    """(limit, text) of the most urgent warning, or None. "needed" is the time of a complete teardown with its reserve."""
    if left <= 0:
        return 0, "The session has ended. Nothing in AWS can be stopped until the lab starts again"
    if left <= needed:
        return 1, f"{left} minutes left. A teardown needs about {needed}: start \"down\" NOW"
    if left <= needed + 15:
        return 2, f"{left} minutes left. Start \"down\" within {left - needed} minutes"
    if left <= needed + 30:
        return 3, f"{left} minutes left. Finish the work and prepare \"down\""
    return None
