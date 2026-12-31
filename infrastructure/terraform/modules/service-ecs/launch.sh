# Writes what the Python services read from files, and then starts the command of the container. The values are secrets of
# the task: they are never printed, and they are removed from the environment when they are only needed as a file.
set -eu
umask 077
cp /etc/ssl/certs/ca-certificates.crt /tmp/ca.pem
chmod 600 /tmp/ca.pem
save() { eval "value=\${$1:-}"; if [ -n "$value" ]; then printf '%s\n' "$value" > "$2"; unset "$1"; fi; value=""; }
save DATA_CA /tmp/data-ca.pem
save DATABASE_CA /tmp/database-ca.pem
save KAFKA_CERTIFICATE /tmp/kafka.pem
save KAFKA_KEY /tmp/kafka.key
save SOURCE_SESSION /tmp/cookies.json
save SOURCE_LIST /tmp/sources.json
# Python trusts the public authorities and the one of the data host.
if [ -f /tmp/data-ca.pem ]; then cat /tmp/data-ca.pem >> /tmp/ca.pem; fi
export SSL_CERT_FILE=/tmp/ca.pem
if [ -n "${RDS_CA_SHA256:-}" ]; then
  python - <<'PY'
import hashlib, os, urllib.request
with urllib.request.urlopen(os.environ["RDS_CA_URL"], timeout=20) as response:
    content = response.read(1_000_000)
if hashlib.sha256(content).hexdigest() != os.environ["RDS_CA_SHA256"]:
    raise SystemExit("Unexpected RDS CA bundle")
with open("/tmp/database-ca.pem", "wb") as file:
    file.write(content)
PY
  export DATABASE_URL="postgresql://$DATABASE_USER:$DATABASE_PASSWORD@$DATABASE_HOST:5432/$DATABASE_NAME?sslmode=verify-full&sslrootcert=/tmp/database-ca.pem"
  unset DATABASE_PASSWORD
fi
case "${DATABASE_URL-unused}" in
  unused|*sslmode=verify-full*) ;;
  *) echo "DATABASE_URL must use sslmode=verify-full" >&2; exit 1 ;;
esac
exec "$@"
