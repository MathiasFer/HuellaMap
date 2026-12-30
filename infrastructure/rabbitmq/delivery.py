"""Confirmed, bounded retry and dead-letter routing for HM-53 consumers."""
import copy
import re

from topology import STAGES


def route_failure(channel, namespace, stage, tag, properties, body, reason, *, retryable=True,
                  delays_ms=(10_000, 30_000, 90_000, 270_000, 900_000)):
    if (stage not in STAGES or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", namespace)
            or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", reason)):
        raise ValueError("Invalid stage, namespace or sanitized reason code")
    if (not delays_ms or len(delays_ms) > 5 or not all(type(ms) is int and 0 < ms <= 900_000 for ms in delays_ms)
            or any(left >= right for left, right in zip(delays_ms, delays_ms[1:]))):
        raise ValueError("Retry schedule must have at most five increasing delays")
    headers = dict(properties.headers or {})
    attempt = headers.get("x-attempt", 0)
    if type(attempt) is not int or attempt < 0:
        retryable, reason, attempt = False, "invalid_attempt", 0
    if not properties.message_id or not headers.get("idempotency-key"):
        retryable, reason = False, "invalid_identity"
    delayed = retryable and attempt < len(delays_ms)
    headers["x-attempt"] = attempt + 1 if delayed else attempt
    headers["x-failure-reason"] = reason
    outgoing = copy.copy(properties)
    outgoing.headers = headers
    outgoing.delivery_mode = 2
    outgoing.expiration = str(delays_ms[attempt]) if delayed else None
    exchange, key = (f"{namespace}.delay", f"{stage}.retry") if delayed else (f"{namespace}.dead", stage)
    # The caller owns the delivery if publish raises. Closing the channel returns it to the broker.
    channel.confirm_delivery()
    channel.basic_publish(exchange, key, body, outgoing, mandatory=True)
    channel.basic_ack(tag)
    return delayed
