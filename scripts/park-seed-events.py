#!/usr/bin/env python3
"""Park the 140 held events of the demo seed in QA, before the backfill of the nine-service release (HM-57).

  park-seed-events.py --account <id>            only checks that they are exactly the expected ones
  park-seed-events.py --account <id> --apply    parks them; it can be repeated

It uses the existing database task, with one transaction in the database of Reports. It needs QA up with a release that has the quarantine
of the outbox (V11), and the outbox off. The reports do not change. The result of the SQL is in the log group of the task.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clean_account  # noqa: E402

COMMAND = 'export PGDATABASE=reports; psql -Xq -v ON_ERROR_STOP=1 -v apply="$APPLY" <<<"$STATEMENTS"'


def overrides(apply):
    sql = (clean_account.JOBS / "park-seed-events.sql").read_text(encoding="utf-8").replace("\r\n", "\n")
    result = [{"name": "bootstrap", "command": [COMMAND], "environment": [
        {"name": "STATEMENTS", "value": sql}, {"name": "APPLY", "value": str(int(apply))}]}]
    if len(json.dumps({"containerOverrides": result})) > 8192:
        raise SystemExit("The statements need more than the 8192 characters that ECS accepts")
    return result


def park(account, apply):
    if account.state.get("lifecycle") != "up" or account.state.get("stage") != "running":
        raise SystemExit("Finish the installation first")
    if any(account.state.get("events", {}).get(name) for name in ("outbox", "backfill")):
        raise SystemExit("Turn off the outbox and the backfill first")
    if not account.enough("park-seed-events", 5 + account.teardown_minutes()):
        raise SystemExit("There is not enough session time for this operation. Nothing was started.")
    account.init()
    config = account.outputs()["database_bootstrap"]
    clean_account.script("run-database-bootstrap").run_task(
        config, config["task_definition"], ("fetch", "bootstrap"), 300, overrides(apply))
    print("The 140 held events of the seed are parked" if apply else "They are the expected 140 events. Nothing was changed: add --apply")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--account", required=True, help="QA account that must own the active credentials.")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    account = clean_account.Account("qa", args.account)
    account.preflight("terraform")
    if not account.load():
        raise SystemExit("This account has no installation")
    with account.exclusive("park-seed-events"):
        account.load()
        park(account, args.apply)


if __name__ == "__main__":
    main()
