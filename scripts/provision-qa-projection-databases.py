"""Prepare the isolated Search, Analytics and optional n8n databases on QA RDS."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import tempfile
import urllib.request

SPEC = importlib.util.spec_from_file_location(
    "qa_rds", Path(__file__).with_name("provision-rds-databases.py")
)
rds = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rds)
CA_SHA256 = "b1711d12bae51838581281e23b6cb97b1074016873b4dafc80ed14002462dd77"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n8n-schema", type=Path, help="Prepare n8n data and grants without switching its runtime")
    args = parser.parse_args()
    databases = {"search": "/huellamap/qa/search/db-password",
                 "analytics": "/huellamap/qa/analytics/db-password"}
    if args.n8n_schema:
        databases["n8n"] = "/huellamap/qa/automation/N8N_DB_PASSWORD"
    if rds.aws("sts", "get-caller-identity")["Account"] != rds.ACCOUNT:
        raise SystemExit("Wrong AWS account")
    info = rds.aws("rds", "describe-db-instances", "--db-instance-identifier", rds.INSTANCE)["DBInstances"][0]
    host = info["Endpoint"]["Address"]
    if (info["PubliclyAccessible"] or not info["StorageEncrypted"] or info["DBInstanceStatus"] != "available"
            or not re.fullmatch(r"[a-z0-9.-]+\.us-east-1\.rds\.amazonaws\.com", host)):
        raise SystemExit("Unexpected QA RDS configuration")
    admin = json.loads(rds.aws("secretsmanager", "get-secret-value", "--secret-id",
                              info["MasterUserSecret"]["SecretArn"])["SecretString"])
    if admin["username"] != info["MasterUsername"]:
        raise SystemExit("Unexpected RDS administrator")
    with tempfile.TemporaryDirectory(prefix="hm37-projections-") as scratch:
        directory = Path(scratch)
        with urllib.request.urlopen(rds.CA_URL, timeout=20) as response:
            cert = response.read(1_000_000)
        if hashlib.sha256(cert).hexdigest() != CA_SHA256:
            raise SystemExit("Unexpected QA RDS CA")
        (directory / "rds.pem").write_bytes(cert)

        def admin_sql(query):
            return rds.sql(directory, host, admin["username"], admin["password"], "postgres", query)

        if admin_sql("SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid();") != "t":
            raise SystemExit("Expected a verified RDS TLS session")
        for name, scope in databases.items():
            owner = admin_sql(f"SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname='{name}';")
            present = admin_sql(f"SELECT rolname FROM pg_roles WHERE rolname='{name}';") == name
            metadata = rds.aws("ssm", "describe-parameters", "--parameter-filters",
                               f"Key=Name,Option=Equals,Values={scope}")["Parameters"]
            if (owner and owner != name) or (present and not metadata):
                raise SystemExit(f"{name}: existing ownership or credential requires reconciliation")
            password = rds.parameter(directory, scope)
            verifier = rds.scram_verifier(password)
            admin_sql(fr"""
SELECT pg_advisory_lock(370037) AS lock_acquired \gset
SELECT 'CREATE ROLE {name} LOGIN PASSWORD ''{verifier}'' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{name}') \gexec
GRANT {name} TO CURRENT_USER WITH SET TRUE;
SELECT 'CREATE DATABASE {name} OWNER {name} TEMPLATE template0'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname='{name}') \gexec
REVOKE CONNECT ON DATABASE {name} FROM PUBLIC;
GRANT CONNECT ON DATABASE {name} TO {name};
""")
            verified = rds.sql(directory, host, name, password, name, """
SELECT ssl AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication)
FROM pg_stat_ssl, pg_roles WHERE pid=pg_backend_pid() AND rolname=current_user;
""")
            if verified != "t":
                raise SystemExit(f"{name}: TLS or isolated permissions could not be verified")
            for database in ("keycloak", "reports"):
                rds.sql(directory, host, name, password, database, "SELECT 1;",
                        expected="permission denied for database")
            print(f"{name}: verified TLS, dedicated role and denied Identity/Reports database access")
        for name, other in (("search", "analytics"), ("analytics", "search")):
            password = rds.parameter(directory, f"/huellamap/qa/{name}/db-password")
            rds.sql(directory, host, name, password, other, "SELECT 1;",
                    expected="permission denied for database")
        print("Cross-projection database access denied.")
        if args.n8n_schema:
            prepare_n8n(rds, admin_sql, directory, host, admin, args.n8n_schema)


def prepare_n8n(rds_module, admin_sql, directory, host, admin, schema):
    scope = "/huellamap/qa/automation/N8N_AUTOMATION_DB_PASSWORD"
    workflow = admin_sql("SELECT rolname FROM pg_roles WHERE rolname='automation_workflow';")
    metadata = rds_module.aws("ssm", "describe-parameters", "--parameter-filters",
                              f"Key=Name,Option=Equals,Values={scope}")["Parameters"]
    if workflow and not metadata:
        raise SystemExit("Existing automation_workflow role requires credential review")
    password = rds_module.parameter(directory, scope)
    verifier = rds_module.scram_verifier(password)
    admin_sql(fr"""
SELECT pg_advisory_lock(370037) AS lock_acquired \gset
SELECT 'CREATE ROLE automation_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='automation_owner') \gexec
SELECT 'CREATE ROLE automation_workflow LOGIN PASSWORD ''{verifier}'' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='automation_workflow') \gexec
GRANT automation_owner TO CURRENT_USER WITH SET TRUE;
GRANT CREATE ON DATABASE n8n TO automation_owner;
GRANT CONNECT ON DATABASE n8n TO automation_workflow;
""")
    rds_module.sql(directory, host, admin["username"], admin["password"], "n8n",
                   schema.read_text(encoding="utf-8"))
    admin_sql("REVOKE CREATE ON DATABASE n8n FROM automation_owner;")
    grants = rds_module.sql(directory, host, "automation_workflow", password, "n8n", """
SELECT has_function_privilege(current_user, 'automation.claim_event(uuid,uuid,text,integer,timestamptz)', 'EXECUTE')
AND NOT has_table_privilege(current_user, 'automation.event_receipt', 'SELECT')
AND ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid();
""")
    if grants != "t":
        raise SystemExit("n8n automation function isolation was not verified")
    print("n8n: prepared PostgreSQL and isolated workflow grants. Existing runtime was untouched.")



if __name__ == "__main__":
    main()
