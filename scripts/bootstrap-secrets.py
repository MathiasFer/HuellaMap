#!/usr/bin/env python3
"""Create the generated SSM secrets that a clean QA or PROD account needs.

Only missing parameters are created. Existing values are never read, printed or replaced, so the command
can be repeated. Without --apply it only reports what is missing.

Not handled here: the RDS administrator (managed by RDS) and the Kafka, Elasticsearch and storage broker
certificates, which belong to their own bootstrap.
"""
import argparse
import base64
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

# Names are relative to /<project>/<environment>/ and match the clean-platform root and the n8n scripts.
GENERATED = (
    "identity-service/DB_PASSWORD",
    "identity-service/BOOTSTRAP_ADMIN_PASSWORD",
    "reports-service/ecs/REPORTS_DB_PASSWORD",
    "search/db-password",
    "search/elasticsearch-password",
    "analytics/db-password",
    "data/elastic-password",
    "automation/N8N_DB_PASSWORD",
    "automation/N8N_AUTOMATION_DB_PASSWORD",
    "automation/N8N_WEBHOOK_SECRET",
    "automation/N8N_ENCRYPTION_KEY",
)
# A restored n8n database can only be read with its original key.
RESTORED_WITH_N8N = "automation/N8N_ENCRYPTION_KEY"
# Issued by third parties, so they are never generated.
EXTERNAL = ("reports-service/ecs/GROQ_API_KEY",)
# Services of HM-68, only with --integration.
WEBHOOK_KEY = "organization/webhook-master-key"
INTEGRATION = ("map/db-password", "organization/db-password", "organization/service-client-secret", WEBHOOK_KEY, "scraper/db-password")
# Prometheus and Grafana in the data host, only with --observability.
OBSERVABILITY = ("observability/client-secret", "observability/grafana-password")
INTEGRATION_EXTERNAL = (
    "deduplication/url", "deduplication/migration-url", "deduplication/database-ca-pem",
    "enrichment/groq-api-key", "scraper/session", "scraper/sources",
)


def aws(region, *args):
    result = subprocess.run(["aws", "--region", region, "--output", "json", *args],
                            capture_output=True, text=True, timeout=60, check=False)
    if result.returncode:
        raise SystemExit(f"AWS operation failed: {args[0]} {args[1]}")
    return json.loads(result.stdout)


def existing(region, names):
    """Metadata only: the values are not requested."""
    rows = aws(region, "ssm", "describe-parameters", "--parameter-filters",
               json.dumps([{"Key": "Name", "Option": "Equals", "Values": list(names)}]))["Parameters"]
    wrong = sorted(row["Name"] for row in rows if row["Type"] != "SecureString")
    if wrong:
        raise SystemExit("These parameters must be SecureString: " + ", ".join(wrong))
    return {row["Name"] for row in rows}


def create(region, name, encoded=False):
    """The value goes through a private file so it never appears in the process list."""
    # Organization reads its key as Base64 of 32 bytes.
    value = base64.b64encode(secrets.token_bytes(32)).decode() if encoded else secrets.token_hex(32)
    with tempfile.TemporaryDirectory(prefix="huellamap-secret-") as directory:
        payload = Path(directory) / "parameter.json"
        with os.fdopen(os.open(payload, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="ascii") as stream:
            json.dump({"Name": name, "Type": "SecureString", "Value": value}, stream)
        # No Overwrite: a parameter created meanwhile makes this fail instead of being replaced.
        aws(region, "ssm", "put-parameter", "--cli-input-json", f"file://{payload}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--environment", choices=("qa", "prod"), required=True)
    parser.add_argument("--expected-account", required=True)
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--project", default="huellamap")
    parser.add_argument("--restored-n8n", action="store_true",
                        help="The n8n database is restored: its original encryption key must already be stored.")
    parser.add_argument("--integration", action="store_true", help="Also the secrets of the services of HM-68.")
    parser.add_argument("--observability", action="store_true", help="Also the secrets of Prometheus and Grafana.")
    parser.add_argument("--apply", action="store_true", help="Create the missing parameters.")
    args = parser.parse_args(argv)

    if aws(args.region, "sts", "get-caller-identity")["Account"] != args.expected_account:
        raise SystemExit("The active credentials do not belong to the expected account")
    prefix = f"/{args.project}/{args.environment}/"
    generated = (*GENERATED, *(INTEGRATION if args.integration else ()), *(OBSERVABILITY if args.observability else ()))
    external = (*EXTERNAL, *(INTEGRATION_EXTERNAL if args.integration else ()))
    found = existing(args.region, [prefix + name for name in (*generated, *external)])
    missing = [name for name in generated if prefix + name not in found]
    if args.restored_n8n and RESTORED_WITH_N8N in missing:
        raise SystemExit(f"Store the original {prefix}{RESTORED_WITH_N8N} first; a new key cannot read the restored database")

    for name in generated:
        if name not in missing:
            print(f"present  {prefix}{name}")
        elif args.apply:
            create(args.region, prefix + name, encoded=name == WEBHOOK_KEY)
            print(f"created  {prefix}{name}")
        else:
            print(f"missing  {prefix}{name}")
    for name in external:
        if prefix + name not in found:
            print(f"external {prefix}{name} (optional, store it by hand)")
    if missing and not args.apply:
        print("Nothing was created. Repeat with --apply.")


if __name__ == "__main__":
    main()
