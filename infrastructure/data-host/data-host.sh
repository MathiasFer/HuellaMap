#!/usr/bin/env bash
# Configures the data host: certificates, secrets, Kafka, Elasticsearch, n8n and the webhook proxy.
# systemd runs it at every start, so it can be repeated. Everything that must survive is in DATA_DIR, the
# separate volume. Private keys leave the host only as SSM SecureString parameters.
#
#   data-host.sh apply    configure and start everything
#   data-host.sh verify   check the allowed and refused connections
set -euo pipefail
umask 077
export AWS_PAGER=""

ROOT="${ROOT:-/opt/huellamap}"
# PROJECT, ENVIRONMENT, AWS_REGION, PRIVATE_IP, DATA_DIR, N8N_DB_CA_SHA256
set -a; . "$ROOT/host.env"; set +a
N8N_DB_HOST=""
RUNTIME="${RUNTIME:-/run/huellamap}"
TLS="$DATA_DIR/tls"
PREFIX="/$PROJECT/$ENVIRONMENT"
TOPIC=reports.events
CLIENTS=(reports search analytics)
# HM-68: RabbitMQ, MongoDB and temporary S3 credentials for the services that need them. Off unless host.env says so.
MESSAGING="${MESSAGING:-0}"
FILES=(-f "$ROOT/compose.yaml" -f "$ROOT/n8n.yaml")
if [[ "$MESSAGING" == 1 ]]; then CLIENTS+=(map organization scraper enrichment deduplication); FILES+=(-f "$ROOT/messaging.yaml"); . "$ROOT/messaging.sh"; fi
RENEW_SECONDS=$((60 * 24 * 3600))

fail() { echo "ERROR: $1" >&2; exit 1; }
secret() { aws ssm get-parameter --region "$AWS_REGION" --name "$PREFIX/$1" --with-decryption --query Parameter.Value --output text; }
compose() {
  docker compose --project-name huellamap-data --project-directory "$ROOT" --env-file "$RUNTIME/data.env" \
    "${FILES[@]}" "$@"
}
kafka() { docker exec huellamap-kafka "/opt/kafka/bin/$1.sh" --bootstrap-server localhost:9092 "${@:2}"; }

# issue <directory> <common name> <extensions>: only when missing, close to expiry or from another CA.
issue() {
  local directory="$TLS/$1"
  mkdir -p "$directory"
  cp "$TLS/ca.pem" "$directory/ca.pem"
  if [[ -s "$directory/server.pem" ]] && openssl x509 -in "$directory/server.pem" -checkend "$RENEW_SECONDS" -noout >/dev/null &&
     openssl verify -CAfile "$TLS/ca.pem" "$directory/server.pem" >/dev/null 2>&1 &&
     { [[ "$3" != *IP:* ]] || openssl verify -CAfile "$TLS/ca.pem" -verify_ip "$PRIVATE_IP" "$directory/server.pem" >/dev/null 2>&1; }; then
    return
  fi
  openssl req -new -newkey rsa:2048 -nodes -subj "/CN=$2" -keyout "$directory/server.key" -out "$directory/request.csr" 2>/dev/null
  openssl x509 -req -sha256 -days 825 -in "$directory/request.csr" -CA "$TLS/ca.pem" -CAkey "$TLS/ca.key" \
    -set_serial "0x$(openssl rand -hex 16)" -extfile <(printf 'basicConstraints=critical,CA:FALSE\n%s\n' "$3") \
    -out "$directory/server.pem" 2>/dev/null
  rm -f "$directory/request.csr" "$directory/broker.p12"
  echo "issued $2"
}

certificates() {
  mkdir -p "$TLS"; chmod 711 "$TLS"
  if [[ ! -s "$TLS/ca.key" ]]; then
    openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 3650 -subj "/CN=$PROJECT $ENVIRONMENT data CA" \
      -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' -addext 'keyUsage=critical,keyCertSign,cRLSign' \
      -keyout "$TLS/ca.key" -out "$TLS/ca.pem" 2>/dev/null
  fi
  local server="extendedKeyUsage=serverAuth
subjectAltName=IP:$PRIVATE_IP,DNS:localhost" name
  issue kafka kafka-broker "$server"
  issue elasticsearch elasticsearch "$server"
  issue proxy n8n-proxy "$server"
  for name in "${CLIENTS[@]}"; do issue "clients/$name" "$PROJECT-$ENVIRONMENT-$name" "extendedKeyUsage=clientAuth"; done

  if [[ ! -s "$TLS/kafka/broker.p12" ]]; then
    openssl rand -hex 24 > "$TLS/kafka/keystore.pass"
    rm -f "$TLS/kafka/truststore.p12"
    openssl pkcs12 -export -name broker -in "$TLS/kafka/server.pem" -inkey "$TLS/kafka/server.key" -certfile "$TLS/ca.pem" \
      -out "$TLS/kafka/broker.p12" -passout "file:$TLS/kafka/keystore.pass"
    docker run --rm --network none --user 0:0 -v "$TLS/kafka:/m" --entrypoint keytool "$(compose config --images kafka)" \
      -importcert -noprompt -alias ca -file /m/ca.pem -keystore /m/truststore.p12 -storetype PKCS12 -storepass:file /m/keystore.pass 2>/dev/null
  fi
  chown -R 1000:1000 "$TLS/kafka"
  chown -R 1000:0 "$TLS/elasticsearch"
  chmod 700 "$TLS/proxy" "$TLS/clients"
}

environment_file() {
  mkdir -p "$RUNTIME"
  local ca="$ROOT/rds-ca.pem"
  if ! sha256sum --status -c - <<<"$N8N_DB_CA_SHA256  $ca" 2>/dev/null; then
    curl -fsS --max-time 30 "https://truststore.pki.rds.amazonaws.com/$AWS_REGION/$AWS_REGION-bundle.pem" -o "$ca"
    sha256sum --status -c - <<<"$N8N_DB_CA_SHA256  $ca" || fail "Unexpected RDS CA bundle"
  fi
  chmod 644 "$ca" "$ROOT/nginx.conf"
  local elastic n8n_key n8n_password
  elastic="$(secret data/elastic-password)"; n8n_key="$(secret automation/N8N_ENCRYPTION_KEY)"; n8n_password="$(secret automation/N8N_DB_PASSWORD)"
  cat "$ROOT/host.env" - > "$RUNTIME/data.env" <<ENV
ELASTIC_PASSWORD=$elastic
N8N_CONTAINER_NAME=huellamap-n8n
N8N_DB_HOST=$N8N_DB_HOST
N8N_DATA_DIR=$DATA_DIR/n8n
N8N_ENCRYPTION_KEY=$n8n_key
N8N_DB_TYPE=postgresdb
N8N_DB_SSL=true
N8N_DB_CA_FILE=$ca
N8N_EXTRA_CA_CERTS=/run/huellamap/rds-ca.pem
N8N_DB_PASSWORD=$n8n_password
N8N_FUNCTION_ALLOW_BUILTIN=crypto
N8N_RUNNERS_ENABLED=true
ENV
}

# This host starts together with RDS. "up" publishes the address only after it compared the restored databases with the backup, so
# nothing here can write in them before.
wait_for_database() {
  local deadline=$((SECONDS + ${DATABASE_WAIT:-1800}))
  until N8N_DB_HOST="$(secret data/database-host 2>/dev/null)" && [[ "$N8N_DB_HOST" == *.* ]]; do
    ((SECONDS < deadline)) || fail "the databases were not published"
    sleep "${DATABASE_POLL:-5}"
  done
}

# publish <parameter> <type> <file>: writes only when the stored value differs.
publish() {
  if [[ "$(secret "$1" 2>/dev/null || :)" != "$(cat "$3")" ]]; then
    aws ssm put-parameter --region "$AWS_REGION" --name "$PREFIX/$1" --type "$2" --overwrite --value "file://$3" >/dev/null
    echo "published $PREFIX/$1"
  fi
}

# elastic <user> <password> <method> <path> [body]: prints the HTTP status. Nothing secret reaches the process list.
elastic() {
  curl -sS -o /dev/null -w '%{http_code}' --cacert "$TLS/ca.pem" -X "$3" "https://$PRIVATE_IP:9200$4" \
    -H 'Content-Type: application/json' ${5:+--data @<(printf '%s' "$5")} -K <(printf 'user = "%s:%s"\n' "$1" "$2")
}

configure() {
  local name principal password search
  kafka kafka-topics --create --if-not-exists --topic "$TOPIC" --partitions 1 --replication-factor 1 \
    --config retention.ms=604800000 --config retention.bytes=1073741824 >/dev/null
  principal="User:CN=$PROJECT-$ENVIRONMENT"
  kafka kafka-acls --add --allow-principal "$principal-reports" --operation Write --operation Read --operation Describe \
    --operation DescribeConfigs --topic "$TOPIC" >/dev/null
  kafka kafka-acls --add --allow-principal "$principal-reports" --operation Read --group reports-n8n-adapter >/dev/null
  local readers=(search analytics)
  if [[ "$MESSAGING" == 1 ]]; then readers+=(map deduplication); fi
  for name in "${readers[@]}"; do
    kafka kafka-acls --add --allow-principal "$principal-$name" --operation Read --operation Describe --topic "$TOPIC" >/dev/null
    kafka kafka-acls --add --allow-principal "$principal-$name" --operation Read --group "$name-service" \
      --resource-pattern-type prefixed >/dev/null
  done

  password="$(secret data/elastic-password)"; search="$(secret search/elasticsearch-password)"
  [[ "$(elastic elastic "$password" PUT /_security/role/huellamap_search "{\"cluster\":[\"monitor\"],\"indices\":[{\"names\":[\"$PROJECT-$ENVIRONMENT-search-reports\",\"huellamap-reports-$ENVIRONMENT-search-v*\"],\"privileges\":[\"read\",\"write\",\"manage\"]}]}")" == 200 ]] || fail "Elasticsearch role"
  [[ "$(elastic elastic "$password" PUT /_security/user/huellamap_search "{\"password\":\"$search\",\"roles\":[\"huellamap_search\"]}")" == 200 ]] || fail "Elasticsearch user"
}

# webhook: HTTP status of a delivery without a token. 401 means that the workflow is active and protected.
webhook() { curl -s -o /dev/null -w '%{http_code}' -m 5 -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:5678/webhook/huellamap-report || :; }
wait_for_n8n() {
  for _ in $(seq 1 180); do
    if curl -fs -o /dev/null -m 5 http://127.0.0.1:5678/healthz/readiness; then return; fi
    sleep 2
  done
  fail "n8n did not start"
}
in_n8n() { docker exec -i huellamap-n8n sh -ec "umask 077; file=\$(mktemp); trap 'rm -f \"\$file\"' EXIT; cat > \"\$file\"; $1" >/dev/null 2>&1; }

# Imports the versioned workflow and its credentials. Repeated only when one of them changes, or when the
# database does not have the active workflow.
workflow() {
  local token password marker="$DATA_DIR/n8n-workflow.sha256" current
  token="$(secret automation/N8N_WEBHOOK_SECRET)"; password="$(secret automation/N8N_AUTOMATION_DB_PASSWORD)"
  [[ "$token$password" =~ ^[A-Za-z0-9_-]+$ ]] || fail "the n8n secrets contain unsupported characters"
  current="$( { cat "$ROOT/workflow.json"; printf '%s|%s|%s' "$token" "$password" "$N8N_DB_HOST"; } | sha256sum)"
  wait_for_n8n
  if [[ "$(cat "$marker" 2>/dev/null || :)" == "$current" ]]; then
    for _ in $(seq 1 30); do if [[ "$(webhook)" == 401 ]]; then return; fi; sleep 2; done
  fi
  in_n8n 'n8n import:credentials --input="$file"' <<JSON || fail "n8n credentials"
[{"id":"huellamap-webhook-jwt","name":"HuellaMap Reports JWT","type":"jwtAuth",
  "data":{"keyType":"passphrase","secret":"$token","algorithm":"HS256"}},
 {"id":"huellamap-automation-db","name":"HuellaMap Automation DB","type":"postgres",
  "data":{"host":"$N8N_DB_HOST","port":5432,"database":"n8n","user":"automation_workflow","password":"$password",
          "ssl":"require","allowUnauthorizedCerts":false,"maxConnections":10}}]
JSON
  in_n8n 'n8n import:workflow --input="$file"' < "$ROOT/workflow.json" || fail "n8n workflow"
  docker exec huellamap-n8n n8n update:workflow --id=f27cc3ed279a3e43 --active=true >/dev/null 2>&1 || fail "n8n workflow activation"
  docker restart huellamap-n8n >/dev/null
  wait_for_n8n
  for _ in $(seq 1 60); do
    if [[ "$(webhook)" == 401 ]]; then printf '%s\n' "$current" > "$marker"; echo "imported the n8n workflow"; return; fi
    sleep 2
  done
  fail "the n8n webhook is not active"
}

apply() {
  mountpoint -q "$DATA_DIR" || fail "$DATA_DIR is not mounted; refusing to write on the root volume"
  environment_file
  certificates
  if [[ "$MESSAGING" == 1 ]]; then messaging_files; fi
  install -d -o 1000 -g 1000 -m 750 "$DATA_DIR/kafka" "$DATA_DIR/n8n"
  install -d -o 1000 -g 0 -m 770 "$DATA_DIR/elasticsearch"
  compose up --detach --remove-orphans --wait --wait-timeout 600 kafka elasticsearch
  configure
  compose pull --quiet || echo "The remaining images are downloaded when they start"
  wait_for_database
  environment_file
  compose up --detach
  workflow
  if [[ "$MESSAGING" == 1 ]]; then messaging; fi
  # Other services read these values when their tasks start, so publish them only once everything works.
  publish kafka/ca-pem SecureString "$TLS/ca.pem"
  publish search/elasticsearch-ca-pem SecureString "$TLS/ca.pem"
  publish automation/N8N_WEBHOOK_CA_PEM SecureString "$TLS/ca.pem"
  local name
  for name in "${CLIENTS[@]}"; do
    publish "kafka/$name/certificate-pem" SecureString "$TLS/clients/$name/server.pem"
    publish "kafka/$name/key-pem" SecureString "$TLS/clients/$name/server.key"
  done
  # The certificates survive the host, so their presence does not say that this host finished.
  cat "${INSTANCE_ID_FILE:-/var/lib/cloud/data/instance-id}" > "$RUNTIME/ready" 2>/dev/null || hostname > "$RUNTIME/ready"
  publish data/host-ready SecureString "$RUNTIME/ready"
  echo "Data host ready"
}

# client <name> <tool> <arguments>: a Kafka tool with the certificate of a service, from its own container.
client() {
  local name="$1" tool="$2" directory; shift 2
  directory="$(mktemp -d "$RUNTIME/client.XXXXXX")"
  printf 'security.protocol=SSL\nssl.truststore.type=PEM\nssl.truststore.location=/c/ca.pem\n' > "$directory/client.properties"
  cp "$TLS/ca.pem" "$directory/ca.pem"
  if [[ "$name" != anonymous ]]; then
    cat "$TLS/clients/$name/server.key" "$TLS/clients/$name/server.pem" > "$directory/client.pem"
    printf 'ssl.keystore.type=PEM\nssl.keystore.location=/c/client.pem\n' >> "$directory/client.properties"
  fi
  chown -R 1000:1000 "$directory"
  timeout 60 docker run --rm -i --network host -v "$directory:/c:ro" --entrypoint "/opt/kafka/bin/$tool.sh" \
    "$(compose config --images kafka)" --bootstrap-server "$PRIVATE_IP:9094" "$@" 2>&1 || :
  rm -rf "$directory"
}

verify() {
  local out password status
  expect() { grep -qE "$2" <<<"$out" || fail "$1: $(grep -oE '[A-Za-z]+Exception' <<<"$out" | sort -u | tr '\n' ' ')"; echo "PASS $1"; }
  consume() { client "$1" kafka-console-consumer --consumer.config /c/client.properties --topic "$TOPIC" --group "$2" --timeout-ms 8000; }
  out="$(consume search search-service-probe)"; expect "search reads $TOPIC" 'Processed a total of'
  out="$(consume analytics analytics-service-probe)"; expect "analytics reads $TOPIC" 'Processed a total of'
  out="$(consume search analytics-service-probe)"; expect "search cannot use the analytics group" GroupAuthorizationException
  out="$(client search kafka-topics --command-config /c/client.properties --create --topic denied)"; expect "search cannot create topics" AuthorizationException
  out="$(client anonymous kafka-topics --command-config /c/client.properties --list)"; expect "a client without certificate is refused" 'SslAuthenticationException|SSL handshake|Failed authentication'
  for name in search analytics; do kafka kafka-consumer-groups --delete --group "$name-service-probe" >/dev/null 2>&1 || :; done

  password="$(secret search/elasticsearch-password)"
  for check in "GET /_security/_authenticate 200" "HEAD /huellamap-reports-$ENVIRONMENT-search-v1 (200|404)" "HEAD /other-index 403" "GET /_security/user 403"; do
    read -r method path status <<<"$check"
    # HEAD needs curl's own option; -X HEAD would wait for a body.
    out="$(if [[ "$method" == HEAD ]]; then curl -sS -I -o /dev/null -w '%{http_code}' --cacert "$TLS/ca.pem" "https://$PRIVATE_IP:9200$path" -K <(printf 'user = "huellamap_search:%s"\n' "$password"); else elastic huellamap_search "$password" "$method" "$path"; fi)"
    expect "Elasticsearch $method $path is $status for search" "^$status$"
  done

  out="$(curl -sS -o /dev/null -w '%{http_code}' --cacert "$TLS/ca.pem" "https://$PRIVATE_IP:8443/")"; expect "the proxy hides the n8n editor" '^404$'
  out="$(curl -sS -o /dev/null -w '%{http_code}' --cacert "$TLS/ca.pem" "https://$PRIVATE_IP:8443/webhook/huellamap-report")"; expect "the webhook only accepts POST" '^403$'
  out="$(curl -sS -o /dev/null -w '%{http_code}' --cacert "$TLS/ca.pem" -X POST -d '{}' "https://$PRIVATE_IP:8443/webhook/huellamap-report")"; expect "the workflow is active and refuses a delivery without a token" '^401$'
}

case "${1:-}" in
  apply) apply ;;
  verify) verify; if [[ "$MESSAGING" == 1 ]]; then verify_messaging; fi ;;
  credentials) [[ "$MESSAGING" == 1 ]] || fail "this host has no storage credentials"; storage_credentials ;;
  *) fail "usage: data-host.sh apply|verify|credentials" ;;
esac
