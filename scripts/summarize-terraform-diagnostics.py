"""Report Terraform error classes and resource addresses without printing provider payloads."""
import json
import re
import sys

CLASSES = (
    "Provider produced inconsistent final plan", "Provider produced inconsistent result after apply",
    "Saved plan is stale", "Error acquiring the state lock", "Error releasing the state lock",
    "creating ECS Task Definition", "deregistering ECS Task Definition", "updating ECS Service",
    "AccessDeniedException", "ClientException", "InvalidParameterException", "Invalid index",
)
ADDRESS = re.compile(r'(?:module\.[a-zA-Z0-9_]+(?:\["[a-zA-Z0-9_-]+"\]|\[\d+\])?\.)*'
                     r'[a-zA-Z0-9_]+\.[a-zA-Z0-9_]+(?:\["[a-zA-Z0-9_-]+"\]|\[\d+\])?')

with open(sys.argv[1], encoding="utf-8") as stream:
    found = False
    for line in stream:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        item = event.get("diagnostic", {})
        if item.get("severity") != "error":
            continue
        found = True
        message = item.get("summary", "") + "\n" + item.get("detail", "")
        kinds = [kind for kind in CLASSES if kind in message]
        address = item.get("address", "")
        label = address if ADDRESS.fullmatch(address) else "Terraform"
        print(f"{label}: {', '.join(kinds) or 'unclassified error (raw provider text withheld)'}")
    if not found:
        print("Terraform failed without a structured error diagnostic.")
