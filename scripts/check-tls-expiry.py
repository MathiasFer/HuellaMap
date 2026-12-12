#!/usr/bin/env python3
"""Verify a TLS endpoint and emit an expiry status suitable for a scheduled job."""

import argparse
from datetime import datetime, timedelta, timezone
import json
import socket
import ssl
import sys


def expiry_status(expires_at, now, minimum_days):
    remaining = expires_at - now
    return {
        "expiresAt": expires_at.isoformat(),
        "daysRemaining": remaining.days,
        "status": "alert" if remaining <= timedelta(days=minimum_days) else "ok",
    }


def inspect(hostname, connect_host, port, ca_file, timeout, minimum_days, tls12_only):
    context = ssl.create_default_context(cafile=ca_file)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if tls12_only:
        context.maximum_version = ssl.TLSVersion.TLSv1_2

    with socket.create_connection((connect_host, port), timeout=timeout) as connection:
        with context.wrap_socket(connection, server_hostname=hostname) as secure:
            certificate = secure.getpeercert()
            issuer = {key: value for rdn in certificate["issuer"] for key, value in rdn}
            expires = datetime.fromtimestamp(ssl.cert_time_to_seconds(certificate["notAfter"]), timezone.utc)
            return {
                "hostname": hostname,
                "connectHost": connect_host,
                "port": port,
                "tlsVersion": secure.version(),
                "issuer": issuer.get("commonName"),
                **expiry_status(expires, datetime.now(timezone.utc), minimum_days),
            }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hostname")
    parser.add_argument("--connect-host", help="Resolve this endpoint but verify the requested hostname and SNI.")
    parser.add_argument("--port", type=int, default=443)
    parser.add_argument("--minimum-days", type=int, default=30)
    parser.add_argument("--timeout", type=float, default=8)
    parser.add_argument("--ca-file", help="Verified private trust bundle for internal probes.")
    parser.add_argument("--tls12-only", action="store_true", help="Test compatibility with TLS 1.2 clients.")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535 or not 0 < args.timeout <= 60 or args.minimum_days < 0:
        parser.error("invalid port, timeout or minimum days")

    try:
        result = inspect(args.hostname, args.connect_host or args.hostname, args.port, args.ca_file,
                         args.timeout, args.minimum_days, args.tls12_only)
    except (OSError, ValueError) as error:
        print(json.dumps({"hostname": args.hostname, "status": "error", "reason": str(error)}))
        return 2

    print(json.dumps(result))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
