#!/usr/bin/env bash
# HM-37/HM-38: mutual TLS listener and per-consumer identities on the QA Kafka broker.
#
# Runs as root on the QA data host (through SSM Run Command):
#   qa-kafka-mtls.sh apply     create or reuse the CA and identities, store them in SSM, add the
#                              SSL listener and the authorizer, grant the consumer ACLs, verify
#   qa-kafka-mtls.sh verify    allowed and denied access checks only
#   qa-kafka-mtls.sh rollback  restart Kafka with the original compose file (data and ACLs kept)
#
# Design (rehearsed on an isolated broker): listener SSL on 9094 requires a client certificate
# signed by the QA Kafka CA; StandardAuthorizer applies ACLs to those principals:
#   User:CN=huellamap-qa-search     Read/Describe reports.events, Read group prefix search-service
#   User:CN=huellamap-qa-analytics  Read/Describe reports.events, Read group prefix analytics-service
# PLAINTEXT 9092 and the controller listener keep their current behaviour (ANONYMOUS is a super
# user) until the Reports producer has its own identity (HM-47); then PLAINTEXT is removed.
#
# Private keys are generated on this host and leave it only as SSM SecureString parameters.
# The data host's compose template is not changed: changing EC2 user data stops the instance.
set -euo pipefail
umask 077

MODE="${1:?usage: qa-kafka-mtls.sh apply|verify|rollback}"
ROOT=/opt/huellamap
DIR="$ROOT/kafka-mtls"
OVERRIDE="$ROOT/compose.kafka-mtls.yaml"
CONTAINER=huellamap-qa-kafka
BROKER_IP=10.10.10.10
TLS_PORT=9094
TOPIC=reports.events
SSM_PREFIX=/huellamap/qa/kafka
REGION=us-east-1
CONSUMERS="search analytics"

compose() { (cd "$ROOT" && docker compose -p huellamap-qa-data "$@"); }
kafka() { docker exec "$CONTAINER" "/opt/kafka/bin/$1.sh" "${@:2}"; }
plain() { kafka "$1" --bootstrap-server localhost:9092 "${@:2}"; }

wait_ready() {
  for _ in $(seq 1 40); do
    if plain kafka-broker-api-versions >/dev/null 2>&1; then return 0; fi
    sleep 3
  done
  echo "Kafka did not become ready"; return 1
}

material() {
  mkdir -p "$DIR"; chmod 0750 "$DIR"
  cd "$DIR"
  if [[ ! -s ca.pem ]]; then
    openssl req -x509 -newkey rsa:3072 -nodes -days 825 -subj "/CN=huellamap-qa-kafka-ca" \
      -keyout ca.key -out ca.pem >/dev/null 2>&1
    issue() {
      local name="$1" ext="$2"
      openssl req -new -newkey rsa:2048 -nodes -subj "/CN=huellamap-qa-$name" -keyout "$name.key" -out "$name.csr" >/dev/null 2>&1
      printf '%s\n' "$ext" > "$name.ext"
      openssl x509 -req -in "$name.csr" -days 825 -CA ca.pem -CAkey ca.key -CAcreateserial -extfile "$name.ext" -out "$name.pem" >/dev/null 2>&1
      rm -f "$name.csr" "$name.ext"
    }
    issue kafka-broker "subjectAltName=IP:$BROKER_IP,DNS:localhost
extendedKeyUsage=serverAuth,clientAuth"
    for name in $CONSUMERS; do issue "$name" "extendedKeyUsage=clientAuth"; done
    openssl rand -hex 24 > keystore.pass
    openssl pkcs12 -export -in kafka-broker.pem -inkey kafka-broker.key -certfile ca.pem -name broker \
      -out broker.p12 -passout "file:keystore.pass"
    echo "created QA Kafka CA and identities (825 days)"
  else
    echo "reusing existing QA Kafka CA and identities"
  fi
  if [[ ! -s truststore.p12 ]]; then  # the image needs a password-protected truststore
    docker run --rm --network none --user 0:0 -v "$DIR:/m" --entrypoint keytool \
      "$(docker inspect -f '{{.Config.Image}}' "$CONTAINER")" -importcert -noprompt -alias huellamap-qa-kafka-ca \
      -file /m/ca.pem -keystore /m/truststore.p12 -storetype PKCS12 -storepass:file /m/keystore.pass >/dev/null
  fi
  for name in $CONSUMERS; do  # test client files: key + chain in one PEM, as the services use
    cat "$name.key" "$name.pem" > "$name.client.pem"
    printf 'security.protocol=SSL\nssl.truststore.type=PEM\nssl.truststore.location=/etc/kafka/secrets/ca.pem\nssl.keystore.type=PEM\nssl.keystore.location=/etc/kafka/secrets/%s.client.pem\n' "$name" > "$name.properties"
  done
  printf 'security.protocol=SSL\nssl.truststore.type=PEM\nssl.truststore.location=/etc/kafka/secrets/ca.pem\n' > anonymous.properties
  chown -R 1000:1000 "$DIR"
  chmod 0600 "$DIR"/*
  openssl verify -CAfile ca.pem kafka-broker.pem search.pem analytics.pem >/dev/null
}

store() {
  local name value
  for entry in "ca-pem:$DIR/ca.pem" "search/certificate-pem:$DIR/search.pem" "search/key-pem:$DIR/search.key" \
               "analytics/certificate-pem:$DIR/analytics.pem" "analytics/key-pem:$DIR/analytics.key"; do
    name="$SSM_PREFIX/${entry%%:*}"; value="${entry#*:}"
    aws ssm put-parameter --region "$REGION" --name "$name" --type SecureString --overwrite \
      --value "file://$value" --query Version --output text >/dev/null
    echo "stored $name (SecureString)"
  done
}

override() {
  cat > "$OVERRIDE" <<EOF
services:
  kafka:
    ports:
      - "$TLS_PORT:$TLS_PORT"
    environment:
      KAFKA_LISTENERS: "PLAINTEXT://:9092,CONTROLLER://:9093,SSL://:$TLS_PORT"
      KAFKA_ADVERTISED_LISTENERS: "PLAINTEXT://$BROKER_IP:9092,SSL://$BROKER_IP:$TLS_PORT"
      KAFKA_LISTENER_SECURITY_PROTOCOL_MAP: "PLAINTEXT:PLAINTEXT,CONTROLLER:PLAINTEXT,SSL:SSL"
      KAFKA_AUTHORIZER_CLASS_NAME: "org.apache.kafka.metadata.authorizer.StandardAuthorizer"
      KAFKA_SUPER_USERS: "User:ANONYMOUS;User:CN=huellamap-qa-kafka-broker"
      KAFKA_SSL_CLIENT_AUTH: "required"
      # The image reads these files from /etc/kafka/secrets (passwords from credential files).
      KAFKA_SSL_KEYSTORE_TYPE: "PKCS12"
      KAFKA_SSL_KEYSTORE_FILENAME: "broker.p12"
      KAFKA_SSL_KEYSTORE_CREDENTIALS: "keystore.pass"
      KAFKA_SSL_KEY_CREDENTIALS: "keystore.pass"
      KAFKA_SSL_TRUSTSTORE_TYPE: "PKCS12"
      KAFKA_SSL_TRUSTSTORE_FILENAME: "truststore.p12"
      KAFKA_SSL_TRUSTSTORE_CREDENTIALS: "keystore.pass"
    volumes:
      - $DIR:/etc/kafka/secrets:ro
EOF
  chmod 0600 "$OVERRIDE"
}

acls() {
  plain kafka-topics --create --if-not-exists --topic "$TOPIC" >/dev/null
  for name in $CONSUMERS; do
    plain kafka-acls --add --allow-principal "User:CN=huellamap-qa-$name" \
      --operation Read --operation Describe --topic "$TOPIC" >/dev/null
    plain kafka-acls --add --allow-principal "User:CN=huellamap-qa-$name" \
      --operation Read --group "$name-service" --resource-pattern-type prefixed >/dev/null
  done
  echo "ACLs: search and analytics may read $TOPIC with their own group prefix"
}

consume() {  # identity group topic -> output of a short consumer session
  timeout 25 docker exec "$CONTAINER" /opt/kafka/bin/kafka-console-consumer.sh \
    --bootstrap-server "localhost:$TLS_PORT" --consumer.config "/etc/kafka/secrets/$1.properties" \
    --topic "$3" --group "$2" --timeout-ms 8000 2>&1 || :
}

verify() {
  local out
  plain kafka-topics --create --if-not-exists --topic hm38.mtls-denied >/dev/null
  for name in $CONSUMERS; do
    out=$(consume "$name" "$name-service-hm38-probe" "$TOPIC")
    if grep -qiE 'Authorization|Authentication|SSL handshake' <<<"$out" || ! grep -q 'Processed a total of' <<<"$out"; then
      echo "FAIL $name cannot read $TOPIC over mutual TLS"; grep -oE '[A-Za-z]+Exception' <<<"$out" | sort -u; return 1
    fi
    plain kafka-consumer-groups --delete --group "$name-service-hm38-probe" >/dev/null 2>&1 || :
    echo "PASS $name reads $TOPIC over mutual TLS"
  done
  out=$(consume search analytics-service "$TOPIC")
  grep -q GroupAuthorizationException <<<"$out" && echo "PASS search cannot use the analytics group" || { echo "FAIL group isolation"; return 1; }
  out=$(consume analytics analytics-service-hm38-probe hm38.mtls-denied)
  grep -q TopicAuthorizationException <<<"$out" && echo "PASS analytics cannot read another topic" || { echo "FAIL topic isolation"; return 1; }
  out=$(timeout 25 docker exec "$CONTAINER" /opt/kafka/bin/kafka-topics.sh --bootstrap-server "localhost:$TLS_PORT" \
        --command-config /etc/kafka/secrets/anonymous.properties --list 2>&1 || :)
  grep -qiE 'SslAuthenticationException|SSL handshake failed|Failed authentication' <<<"$out" \
    && echo "PASS connection without a client certificate is rejected" || { echo "FAIL no-certificate rejection"; return 1; }
  plain kafka-topics --delete --topic hm38.mtls-denied >/dev/null 2>&1 || :
  plain kafka-consumer-groups --delete --group analytics-service-hm38-probe >/dev/null 2>&1 || :
  plain kafka-topics --list >/dev/null && echo "PASS PLAINTEXT 9092 unchanged for existing clients"
}

case "$MODE" in
  apply)
    test -f "$ROOT/compose.yaml"
    # The original compose must reproduce the running broker exactly, so rollback is exact.
    [[ "$(compose -f compose.yaml config --hash kafka | awk '{print $2}')" == \
       "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.config-hash"}}' "$CONTAINER")" ]] \
      || { echo "compose.yaml does not reproduce the running broker; stopping"; exit 3; }
    material
    store
    override
    compose -f compose.yaml -f "$(basename "$OVERRIDE")" up -d --no-deps kafka
    wait_ready
    acls
    verify
    ;;
  verify)
    verify
    ;;
  rollback)
    compose -f compose.yaml up -d --no-deps kafka
    wait_ready
    rm -f "$OVERRIDE"
    echo "Kafka restarted with the original configuration; certificates and SSM parameters kept"
    ;;
  *) echo "unknown mode $MODE"; exit 2 ;;
esac
