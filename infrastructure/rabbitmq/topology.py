"""Render the local HM-53 topology as importable RabbitMQ definitions."""
import argparse
import json
import re

STAGES = {
    "scraper": "scrape.requested",
    "enrichment": "post.collected",
    "deduplication": "post.enriched",
    "reports": "post.assessed",
    "organization": "organization.batch.requested",
}


def definitions(namespace, vhost):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", namespace) or not vhost:
        raise ValueError("Use a simple lower-case namespace and a non-empty vhost")
    exchanges = [f"{namespace}.{name}" for name in ("work", "delay", "dead")]
    work, delay, dead = exchanges
    queues, bindings, policies = [], [], []

    def bind(queue, exchange, key):
        name = f"{namespace}.{queue}"
        arguments = {"x-queue-type": "quorum"}
        if queue.endswith(".dlq"):
            arguments["x-delivery-limit"] = -1  # An operator's unsuccessful redrive cannot discard a dead letter.
        queues.append({"name": name, "vhost": vhost, "durable": True, "auto_delete": False,
                       "arguments": arguments})
        bindings.append({"source": exchange, "vhost": vhost, "destination": name,
                         "destination_type": "queue", "routing_key": key, "arguments": {}})
        return name

    def dead_letter(queue, exchange, key, limit, ttl=None):
        options = {"dead-letter-exchange": exchange, "dead-letter-routing-key": key,
                   "dead-letter-strategy": "at-least-once", "overflow": "reject-publish",
                   "delivery-limit": limit}
        if ttl is not None:
            options["message-ttl"] = ttl
        policies.append({"name": queue, "vhost": vhost, "pattern": "^" + re.escape(queue) + "$",
                         "apply-to": "quorum_queues", "priority": 20, "definition": options})

    for stage, key in STAGES.items():
        bind(f"{stage}.dlq", dead, stage)
        dead_letter(bind(f"{stage}.work", work, key), dead, stage, 5)
        dead_letter(bind(f"{stage}.retry", delay, f"{stage}.retry"), work, key, 5, 900_000)
    dead_letter(bind("enrichment.wait", delay, "enrichment.wait"),
                work, STAGES["enrichment"], 5, 86_400_000)
    return {
        "vhosts": [{"name": vhost}],
        "exchanges": [{"name": name, "vhost": vhost, "type": "direct", "durable": True,
                       "auto_delete": False, "internal": False, "arguments": {}} for name in exchanges],
        "queues": queues, "bindings": bindings, "policies": policies,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--namespace", default="local")
    parser.add_argument("--vhost", default="/")
    args = parser.parse_args()
    print(json.dumps(definitions(args.namespace, args.vhost), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
