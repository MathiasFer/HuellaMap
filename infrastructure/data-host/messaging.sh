# Part of data-host.sh, only with MESSAGING=1 (HM-68). RabbitMQ with the topology of HM-53, MongoDB for Enrichment, MQTT
# for the telemetry of the Scraper (HM-70) and temporary S3 credentials. No task has an AWS role, so this host gives each service a session limited to its prefix.
QUEUE_SERVICES=(scraper enrichment deduplication reports organization)

# The passwords are created here and stay in the data volume, like the CA. The services get them through SSM.
stored() {
  local file="$DATA_DIR/passwords/$1"
  mkdir -p "$DATA_DIR/passwords"
  [[ -s "$file" ]] || openssl rand -hex 24 > "$file"
  cat "$file"
}

messaging_files() {
  local server="extendedKeyUsage=serverAuth
subjectAltName=IP:$PRIVATE_IP,DNS:localhost" name
  for name in rabbitmq mongodb mqtt; do issue "$name" "$name" "$server"; done
  cat "$TLS/mongodb/server.key" "$TLS/mongodb/server.pem" > "$TLS/mongodb/mongo.pem"
  # Users of the two images.
  chown -R 100:101 "$TLS/rabbitmq"; chown -R 999:999 "$TLS/mongodb"; chown -R 1883:1883 "$TLS/mqtt"
  install -d -o 100 -g 101 -m 750 "$DATA_DIR/rabbitmq"
  install -d -o 999 -g 999 -m 750 "$DATA_DIR/mongodb"
  install -d -g 101 -m 750 "$RUNTIME/storage"
  chmod 644 "$ROOT/rabbitmq.conf" "$ROOT/storage.conf" "$ROOT/mosquitto.conf" "$ROOT/mqtt-monitor.sh"
  mqtt_files
}

# The Scraper only writes its telemetry and the monitor only reads it. The broker gets the hash of each password.
mqtt_files() {
  local folder="$RUNTIME/mqtt" topic="$ENVIRONMENT/scraper/telemetry" image
  image="$(compose config --images mqtt | head -1)"
  install -d -m 755 "$folder" "$folder/monitor"
  printf 'scraper:%s\nmonitor:%s\n' "$(stored mqtt-scraper)" "$(stored mqtt-monitor)" > "$folder/passwords.next"
  docker run --rm --network none -v "$folder:/access" --entrypoint mosquitto_passwd "$image" -U /access/passwords.next
  mv -f "$folder/passwords.next" "$folder/passwords"
  printf 'user scraper\ntopic write %s/#\nuser monitor\ntopic read %s/#\n' "$topic" "$topic" > "$folder/acl"
  printf -- '-h localhost\n-p 8883\n--cafile /tls/ca.pem\n-V 5\n-q 1\n-u monitor\n-P %s\n-t %s/#\n' "$(stored mqtt-monitor)" "$topic" > "$folder/monitor/mosquitto_sub"
  chown 1883:1883 "$folder/passwords" "$folder/acl" "$folder/monitor/mosquitto_sub"
  chmod 400 "$folder/passwords" "$folder/acl" "$folder/monitor/mosquitto_sub"
}

rabbit() { docker exec huellamap-rabbitmq timeout 60 rabbitmqctl -q "$@"; }

# Adds the users to the topology. Each service reads only its work queue, and nobody can create or delete anything. Only the
# hash of each password reaches the container.
broker_definitions() {
  python3 "$ROOT/topology.py" --namespace "$ENVIRONMENT" | python3 -c '
import base64, hashlib, json, os, pathlib, sys
space, folder = sys.argv[1], pathlib.Path(sys.argv[2])
definitions, work = json.load(sys.stdin), rf"^{space}\.work$"
writes = {"scraper": work, "organization": work, "reports": rf"^{space}\.(delay|dead)$"}
definitions["users"], definitions["permissions"] = [], []
for name in sys.argv[3:]:
    salt, password = os.urandom(4), (folder / f"rabbitmq-{name}").read_text().strip()
    definitions["users"].append({"name": name, "tags": [], "hashing_algorithm": "rabbit_password_hashing_sha256",
        "password_hash": base64.b64encode(salt + hashlib.sha256(salt + password.encode()).digest()).decode()})
    definitions["permissions"].append({"user": name, "vhost": "/", "configure": "^$",
        "write": writes.get(name, rf"^{space}\.(work|delay|dead)$"),
        "read": "^$" if name == "scraper" else rf"^{space}\.{name}\.work$"})
json.dump(definitions, sys.stdout)' "$ENVIRONMENT" "$DATA_DIR/passwords" "${QUEUE_SERVICES[@]}"
}

messaging() {
  local name password
  for name in "${QUEUE_SERVICES[@]}"; do stored "rabbitmq-$name" >/dev/null; done
  # rabbitmqctl waits forever when it reads from its input, so the definitions go through a file of the container.
  broker_definitions | docker exec -i huellamap-rabbitmq sh -ec 'umask 077; cat > /tmp/definitions.json
    timeout 60 rabbitmqctl -q import_definitions /tmp/definitions.json; rm -f /tmp/definitions.json' >/dev/null || fail "RabbitMQ definitions"
  if [[ "$(rabbit list_users --no-table-headers)" == *guest* ]]; then rabbit delete_user guest >/dev/null; fi
  for name in "${QUEUE_SERVICES[@]}"; do
    printf 'amqps://%s:%s@%s:5671' "$name" "$(stored "rabbitmq-$name")" "$PRIVATE_IP" > "$RUNTIME/url"
    publish "rabbitmq/$name/url" SecureString "$RUNTIME/url"
  done

  printf 'mqtts://scraper:%s@%s:8883/%s/scraper/telemetry' "$(stored mqtt-scraper)" "$PRIVATE_IP" "$ENVIRONMENT" > "$RUNTIME/url"
  publish mqtt/scraper/url SecureString "$RUNTIME/url"

  password="$(stored mongodb-enrichment)"
  mongo <<JS >/dev/null || fail "MongoDB users"
const admin = db.getSiblingDB("admin"), data = db.getSiblingDB("enrichment"), root = "$(stored mongodb-root)", password = "$password";
// Without users MongoDB accepts the first one from its own container. After that, only with the password.
let signedIn = false;
try { signedIn = Boolean(admin.auth("root", root)); } catch (error) { }
if (!signedIn) { admin.createUser({user: "root", pwd: root, roles: ["root"]}); admin.auth("root", root); }
const roles = [{role: "readWrite", db: "enrichment"}];
if (data.getUser("enrichment")) data.updateUser("enrichment", {pwd: password, roles}); else data.createUser({user: "enrichment", pwd: password, roles});
JS
  # The task writes the CA in this path.
  printf 'mongodb://enrichment:%s@%s:27017/enrichment?authSource=enrichment&tls=true&tlsCAFile=/tmp/data-ca.pem' "$password" "$PRIVATE_IP" > "$RUNTIME/url"
  publish mongodb/enrichment/url SecureString "$RUNTIME/url"
  rm -f "$RUNTIME/url"
  storage_credentials
}
mongo() { docker exec -i huellamap-mongodb mongosh --quiet --norc --host localhost --tls --tlsCAFile /tls/ca.pem --file /dev/stdin; }

# storage_policy <prefixes separated by commas> <actions separated by commas>
storage_policy() {
  local bucket="arn:aws:s3:::$STORAGE_BUCKET" prefix objects="" folders="" actions
  for prefix in ${1//,/ }; do objects+=",\"$bucket/$prefix/*\""; folders+=",\"$prefix/*\""; done
  actions="\"s3:${2//,/\",\"s3:}\""
  # Listing is what makes S3 answer "not found" instead of "denied" for a file that does not exist.
  printf '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":[%s],"Resource":[%s]},{"Effect":"Allow","Action":"s3:ListBucket","Resource":"%s","Condition":{"StringLike":{"s3:prefix":[%s]}}}]}' \
    "$actions" "${objects#,}" "$bucket" "${folders#,}"
}

# A timer repeats it. The sessions last one hour, the maximum for a role that assumes a role.
storage_credentials() {
  local row name failed=0 file
  for row in "scraper raw-posts PutObject" "enrichment raw-posts GetObject" "deduplication raw-posts GetObject" \
             "organization batches,exports GetObject,PutObject,DeleteObject"; do
    read -r name prefixes actions <<<"$row"
    file="$RUNTIME/storage/$name.json"
    if aws sts assume-role --region "$AWS_REGION" --role-arn "$STORAGE_ROLE_ARN" --role-session-name "$PROJECT-$ENVIRONMENT-$name" \
        --duration-seconds 3600 --policy "$(storage_policy "$prefixes" "$actions")" --output json \
        --query 'Credentials.{AccessKeyId:AccessKeyId,SecretAccessKey:SecretAccessKey,Token:SessionToken,Expiration:Expiration}' \
        | sed 's/+00:00"/Z"/' > "$file.next" && [[ -s "$file.next" ]]; then
      chgrp 101 "$file.next"; chmod 640 "$file.next"; mv -f "$file.next" "$file"
    else rm -f "$file.next"; echo "ERROR: no storage credentials for $name" >&2; failed=1; fi
  done
  return "$failed"
}

verify_messaging() {
  local name out space="$ENVIRONMENT"
  expect_text() { grep -qE "$2" <<<"$out" || fail "$1"; echo "PASS $1"; }
  out="$(rabbit list_queues --no-table-headers name type)"; expect_text "the work queues exist" "^$space\\.enrichment\\.work[[:space:]]+quorum"
  out="$(rabbit list_users --no-table-headers)"; if grep -q '^guest' <<<"$out"; then fail "guest exists"; fi
  out="$(rabbit list_permissions --no-table-headers)"; expect_text "the scraper only publishes" "^scraper[[:space:]]+\\^\\\$[[:space:]]+\\^$space\\\\\\.work\\\$[[:space:]]+\\^\\\$"
  out="$(docker exec huellamap-mongodb mongosh --quiet --norc --host localhost --tls --tlsCAFile /tls/ca.pem --eval 'try { db.getSiblingDB("enrichment").posts.countDocuments() } catch (e) { print(e.codeName) }' 2>&1)"
  expect_text "MongoDB refuses a client without a password" 'Unauthorized'
  verify_mqtt
  request() { curl -sS -o /dev/null -w '%{http_code}' --cacert "$TLS/ca.pem" "$@" "https://$PRIVATE_IP:8443/storage-credentials"; }
  out="$(request)"; expect_text "storage credentials need a certificate" '^403$'
  out="$(request --cert "$TLS/clients/map/server.pem" --key "$TLS/clients/map/server.key")"; expect_text "a service without files gets no storage credentials" '^403$'
  for name in scraper enrichment deduplication organization; do
    out="$(request --cert "$TLS/clients/$name/server.pem" --key "$TLS/clients/$name/server.key")"; expect_text "$name gets its own storage credentials" '^200$'
  done
}

# mqtt_client <user> <tool> <arguments>: a client of its own container, with the password outside the process list.
mqtt_client() {
  local folder user="$1" tool="$2"; shift 2
  folder="$(mktemp -d "$RUNTIME/mqtt.XXXXXX")"
  printf -- '-h %s\n-p 8883\n--cafile /options/ca.pem\n-V 5\n-q 1\n' "$PRIVATE_IP" > "$folder/$tool"
  if [[ "$user" != anonymous ]]; then printf -- '-u %s\n-P %s\n' "$user" "$(stored "mqtt-$user")" >> "$folder/$tool"; fi
  cp "$TLS/ca.pem" "$folder/ca.pem"; chown -R 1883:1883 "$folder"
  timeout 30 docker run --rm --network host -u 1883 -e XDG_CONFIG_HOME=/options -v "$folder:/options:ro" \
    --entrypoint "$tool" "$(compose config --images mqtt | head -1)" "$@" 2>&1 || :
  rm -rf "$folder"
}

verify_mqtt() {
  local topic="$ENVIRONMENT/scraper/telemetry"
  out="$(mqtt_client anonymous mosquitto_pub -t "$topic/run" -m '{}')"; expect_text "MQTT refuses a client without a password" 'Not authorized|not authorised'
  out="$(mqtt_client monitor mosquitto_pub -t "$topic/run" -m '{}')"; expect_text "the monitor cannot publish" 'Not authorized'
  out="$(mqtt_client scraper mosquitto_pub -t "$ENVIRONMENT/other" -m '{}')"; expect_text "the scraper only publishes its telemetry" 'Not authorized'
}
